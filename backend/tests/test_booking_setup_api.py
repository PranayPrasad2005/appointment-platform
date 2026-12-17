"""Dashboard setup and customer routes over HTTP: validation, roles and tenant isolation."""
import uuid

import pytest


@pytest.fixture()
def owner(member):
    return member("owner")


def post(api, who, path, body):
    return api.post(path, json=body, headers=who.headers)


def new_staff(api, who, name="Asha", **extra):
    r = post(api, who, "/staff", {"name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def new_service(api, who, name="Haircut", **extra):
    body = {"name": name, "duration_minutes": 30, "price_minor": 50000, "currency": "INR", **extra}
    r = post(api, who, "/services", body)
    assert r.status_code == 201, r.text
    return r.json()


def new_customer(api, who, name="Priya", phone="+919876543210", **extra):
    r = post(api, who, "/customers", {"name": name, "phone": phone, **extra})
    assert r.status_code == 201, r.text
    return r.json()


# --- settings -------------------------------------------------------------------------

def test_settings_defaults_and_update(api, owner):
    assert api.get("/booking-settings", headers=owner.headers).json() == {
        "timezone": "UTC",
        "country_code": None,
        "min_lead_minutes": 60,
        "booking_horizon_days": 60,
        "cancel_cutoff_minutes": 1440,
        "slot_interval_minutes": 15,
        "public_booking_enabled": True,
    }
    r = api.patch(
        "/booking-settings",
        json={"timezone": "Asia/Kolkata", "country_code": "in", "cancel_cutoff_minutes": 120},
        headers=owner.headers,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["timezone"], r.json()["country_code"], r.json()["cancel_cutoff_minutes"]) == (
        "Asia/Kolkata", "IN", 120,
    )
    # null clears the country (only + numbers are then accepted) ...
    assert api.patch("/booking-settings", json={"country_code": None}, headers=owner.headers).json()["country_code"] is None
    # ... and an empty body changes nothing.
    assert api.patch("/booking-settings", json={}, headers=owner.headers).json()["timezone"] == "Asia/Kolkata"


@pytest.mark.parametrize(
    "body",
    [
        {"timezone": "India/Delhi"},
        {"timezone": "../../etc/passwd"},
        {"country_code": "XX"},
        {"slot_interval_minutes": 7},
        {"min_lead_minutes": -1},
        {"booking_horizon_days": 0},
        {"min_lead_minutes": None},
        {"plan": "enterprise"},  # not a booking setting
    ],
)
def test_invalid_settings_are_refused(api, owner, body):
    assert api.patch("/booking-settings", json=body, headers=owner.headers).status_code == 422


# --- staff and services ------------------------------------------------------------------

def test_staff_lifecycle(api, owner, member):
    staff = new_staff(api, owner)
    assert staff["active"] is True and staff["service_ids"] == []
    login = member("staff", tenant_id=owner.tenant_id)
    r = api.patch(f"/staff/{staff['id']}", json={"name": "Asha K", "user_id": str(login.user_id)}, headers=owner.headers)
    assert (r.json()["name"], r.json()["user_id"]) == ("Asha K", str(login.user_id))
    r = api.patch(f"/staff/{staff['id']}", json={"active": False, "user_id": None}, headers=owner.headers)
    assert (r.json()["active"], r.json()["user_id"]) == (False, None)
    assert [s["name"] for s in api.get("/staff", headers=owner.headers).json()] == ["Asha K"]


def test_staff_link_must_be_a_member_and_unique(api, owner, member):
    outsider = member("staff")  # a member of another tenant
    r = post(api, owner, "/staff", {"name": "X", "user_id": str(outsider.user_id)})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_input")
    login = member("staff", tenant_id=owner.tenant_id)
    new_staff(api, owner, user_id=str(login.user_id))
    r = post(api, owner, "/staff", {"name": "Again", "user_id": str(login.user_id)})
    assert (r.status_code, r.json()["code"]) == (409, "staff_user_taken")


def test_services_create_update_and_validation(api, owner):
    svc = new_service(api, owner, buffer_minutes=10)
    assert (svc["duration_minutes"], svc["buffer_minutes"], svc["active"]) == (30, 10, True)
    r = api.patch(f"/services/{svc['id']}", json={"price_minor": 60000, "active": False}, headers=owner.headers)
    assert (r.json()["price_minor"], r.json()["active"]) == (60000, False)
    for bad in [{"currency": "inr"}, {"duration_minutes": 0}, {"price_minor": -1}, {"buffer_minutes": 241}]:
        body = {"name": "Bad", "duration_minutes": 30, "price_minor": 0, "currency": "INR", **bad}
        assert post(api, owner, "/services", body).status_code == 422, bad


def test_assigning_services_to_staff_replaces_the_list(api, owner, member):
    staff = new_staff(api, owner)
    cut, colour = new_service(api, owner, "Cut"), new_service(api, owner, "Colour")
    put = lambda ids: api.put(f"/staff/{staff['id']}/services", json={"service_ids": ids}, headers=owner.headers)  # noqa: E731
    assert sorted(put([cut["id"], colour["id"]]).json()["service_ids"]) == sorted([cut["id"], colour["id"]])
    assert put([colour["id"]]).json()["service_ids"] == [colour["id"]]
    assert put([]).json()["service_ids"] == []
    their_service = new_service(api, member("owner"))
    assert put([their_service["id"]]).status_code == 404  # another tenant's service does not exist here


# --- hours and exceptions -------------------------------------------------------------------

def test_weekly_hours_are_replaced_as_a_whole(api, owner):
    staff = new_staff(api, owner)
    url = f"/staff/{staff['id']}/hours"
    week = [
        {"weekday": 2, "start_time": "14:00", "end_time": "18:00"},
        {"weekday": 2, "start_time": "09:00", "end_time": "12:00"},
        {"weekday": 1, "start_time": "09:00", "end_time": "17:00"},
    ]
    r = api.put(url, json={"intervals": week}, headers=owner.headers)
    assert r.status_code == 200, r.text
    assert [(i["weekday"], i["start_time"]) for i in r.json()] == [(1, "09:00:00"), (2, "09:00:00"), (2, "14:00:00")]
    api.put(url, json={"intervals": week[:1]}, headers=owner.headers)
    assert len(api.get(url, headers=owner.headers).json()) == 1


@pytest.mark.parametrize(
    "intervals",
    [
        [{"weekday": 1, "start_time": "09:00", "end_time": "12:00"},
         {"weekday": 1, "start_time": "11:00", "end_time": "13:00"}],
        [{"weekday": 1, "start_time": "17:00", "end_time": "09:00"}],
        [{"weekday": 0, "start_time": "09:00", "end_time": "10:00"}],
        [{"weekday": 1, "start_time": "09:00+05:30", "end_time": "10:00+05:30"}],
    ],
    ids=["overlap", "backwards", "weekday-0", "with-offset"],
)
def test_invalid_hours_are_refused(api, owner, intervals):
    staff = new_staff(api, owner)
    assert api.put(f"/staff/{staff['id']}/hours", json={"intervals": intervals}, headers=owner.headers).status_code == 422


def test_exceptions_create_list_and_delete(api, owner):
    staff = new_staff(api, owner)
    holiday = post(api, owner, "/availability-exceptions",
                   {"starts_at": "2026-12-25T00:00", "ends_at": "2026-12-26T00:00", "reason": "Christmas"})
    assert holiday.status_code == 201, holiday.text
    dentist = post(api, owner, "/availability-exceptions",
                   {"staff_id": staff["id"], "starts_at": "2027-01-11T13:00", "ends_at": "2027-01-11T15:00"}).json()
    listed = api.get("/availability-exceptions?from=2027-01-01&to=2027-01-31", headers=owner.headers).json()
    assert [e["id"] for e in listed] == [dentist["id"]]
    assert len(api.get("/availability-exceptions", headers=owner.headers).json()) == 2
    assert api.delete(f"/availability-exceptions/{dentist['id']}", headers=owner.headers).status_code == 204
    assert api.delete(f"/availability-exceptions/{dentist['id']}", headers=owner.headers).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"starts_at": "2026-12-25T00:00+05:30", "ends_at": "2026-12-26T00:00+05:30"},
        {"starts_at": "2026-12-26T00:00", "ends_at": "2026-12-25T00:00"},
        {"staff_id": str(uuid.uuid4()), "starts_at": "2026-12-25T00:00", "ends_at": "2026-12-26T00:00"},
    ],
    ids=["offset", "backwards", "unknown-staff"],
)
def test_invalid_exceptions_are_refused(api, owner, body):
    assert post(api, owner, "/availability-exceptions", body).status_code in (404, 422)


# --- customers ----------------------------------------------------------------------------------

def test_customer_phone_is_normalised_with_the_tenant_country(api, owner):
    api.patch("/booking-settings", json={"country_code": "IN"}, headers=owner.headers)
    c = new_customer(api, owner, phone="098765 43210", email="priya@example.com")
    assert (c["phone"], c["email"], c["whatsapp_opt_in"]) == ("+919876543210", "priya@example.com", False)
    r = post(api, owner, "/customers", {"name": "Bad", "phone": "12345"})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_phone")


def test_duplicate_phone_reports_the_existing_customer(api, owner):
    first = new_customer(api, owner)
    r = post(api, owner, "/customers", {"name": "Someone", "phone": "+91 98765 43210"})
    assert (r.status_code, r.json()["code"], r.json()["existing_id"]) == (409, "duplicate_phone", first["id"])
    other = new_customer(api, owner, name="Ravi", phone="+919812345678")
    r = api.patch(f"/customers/{other['id']}", json={"phone": "+919876543210"}, headers=owner.headers)
    assert (r.status_code, r.json()["existing_id"]) == (409, first["id"])


def test_customer_update(api, owner):
    c = new_customer(api, owner, email="old@example.com")
    r = api.patch(f"/customers/{c['id']}", json={"name": "Priya S", "email": None, "whatsapp_opt_in": True},
                  headers=owner.headers)
    assert (r.json()["name"], r.json()["email"], r.json()["whatsapp_opt_in"]) == ("Priya S", None, True)
    assert r.json()["updated_at"] >= c["updated_at"]
    assert api.patch(f"/customers/{c['id']}", json={"name": None}, headers=owner.headers).status_code == 422


def test_customer_search_by_name_phone_and_email(api, owner):
    new_customer(api, owner, "Priya Sharma", "+919876543210", email="priya@example.com")
    new_customer(api, owner, "Ravi Kumar", "+919812345678")
    new_customer(api, owner, "100% Real_Name", "+919811111111")

    def names(q):
        return [c["name"] for c in api.get("/customers", params={"q": q}, headers=owner.headers).json()["items"]]

    assert names("SHAR") == ["Priya Sharma"]
    assert names("12345") == ["Ravi Kumar"]
    assert names("priya@example.com") == ["Priya Sharma"]
    assert names("%") == ["100% Real_Name"]  # LIKE wildcards are matched literally
    assert names("_") == ["100% Real_Name"]
    assert len(names("")) == 3


def test_customer_list_pages_with_a_cursor(api, owner):
    for i, name in enumerate(["e", "B", "a", "D", "c"]):
        new_customer(api, owner, name, f"+9198765432{i:02d}")
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = api.get("/customers", params=params, headers=owner.headers).json()
        seen += [c["name"] for c in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert (seen, pages) == (["a", "B", "c", "D", "e"], 3)
    assert api.get("/customers", params={"cursor": "not-a-cursor"}, headers=owner.headers).status_code == 422
    assert api.get("/customers", params={"limit": 101}, headers=owner.headers).status_code == 422


# --- roles ----------------------------------------------------------------------------------------

def test_staff_role_can_read_setup_but_not_change_it(api, owner, member):
    staff = new_staff(api, owner)
    svc = new_service(api, owner)
    worker = member("staff", tenant_id=owner.tenant_id)
    for path in ["/booking-settings", "/staff", f"/staff/{staff['id']}", f"/staff/{staff['id']}/hours",
                 "/services", f"/services/{svc['id']}", "/availability-exceptions"]:
        assert api.get(path, headers=worker.headers).status_code == 200, path
    writes = [
        ("patch", "/booking-settings", {"min_lead_minutes": 0}),
        ("post", "/staff", {"name": "Me"}),
        ("patch", f"/staff/{staff['id']}", {"name": "Me"}),
        ("put", f"/staff/{staff['id']}/services", {"service_ids": []}),
        ("put", f"/staff/{staff['id']}/hours", {"intervals": []}),
        ("post", "/services", {"name": "Free", "duration_minutes": 5, "price_minor": 0, "currency": "INR"}),
        ("patch", f"/services/{svc['id']}", {"price_minor": 0}),
        ("post", "/availability-exceptions", {"starts_at": "2027-01-01T00:00", "ends_at": "2027-01-02T00:00"}),
    ]
    for method, path, body in writes:
        assert getattr(api, method)(path, json=body, headers=worker.headers).status_code == 403, path


def test_staff_role_cannot_use_customers(api, owner, member):
    c = new_customer(api, owner)
    worker = member("staff", tenant_id=owner.tenant_id)
    assert api.get("/customers", headers=worker.headers).status_code == 403
    assert api.get(f"/customers/{c['id']}", headers=worker.headers).status_code == 403
    assert post(api, worker, "/customers", {"name": "X", "phone": "+919812345678"}).status_code == 403


def test_manager_has_owner_rights_here(api, owner, member):
    boss = member("manager", tenant_id=owner.tenant_id)
    assert post(api, boss, "/staff", {"name": "Hired"}).status_code == 201
    assert post(api, boss, "/customers", {"name": "X", "phone": "+919812345678"}).status_code == 201


def test_requests_without_a_token_are_refused(api):
    for path in ["/booking-settings", "/staff", "/services", "/customers", "/availability-exceptions"]:
        assert api.get(path).status_code == 401, path


# --- tenant isolation ------------------------------------------------------------------------------

def test_other_tenants_rows_do_not_exist_for_you(api, owner, member):
    victim = member("owner")
    their_staff, their_service = new_staff(api, victim), new_service(api, victim)
    their_customer = new_customer(api, victim)
    their_off = post(api, victim, "/availability-exceptions",
                     {"starts_at": "2027-01-01T00:00", "ends_at": "2027-01-02T00:00"}).json()
    for path in [f"/staff/{their_staff['id']}", f"/staff/{their_staff['id']}/hours",
                 f"/services/{their_service['id']}", f"/customers/{their_customer['id']}"]:
        assert api.get(path, headers=owner.headers).status_code == 404, path
    assert api.patch(f"/staff/{their_staff['id']}", json={"name": "X"}, headers=owner.headers).status_code == 404
    assert api.patch(f"/services/{their_service['id']}", json={"active": False}, headers=owner.headers).status_code == 404
    assert api.patch(f"/customers/{their_customer['id']}", json={"name": "X"}, headers=owner.headers).status_code == 404
    assert api.put(f"/staff/{their_staff['id']}/hours", json={"intervals": []}, headers=owner.headers).status_code == 404
    assert api.delete(f"/availability-exceptions/{their_off['id']}", headers=owner.headers).status_code == 404
    for path in ["/staff", "/services", "/customers", "/availability-exceptions"]:
        body = api.get(path, headers=owner.headers).json()
        assert (body["items"] if isinstance(body, dict) else body) == [], path
    # The victim's data is untouched.
    assert api.get(f"/services/{their_service['id']}", headers=victim.headers).json()["active"] is True
