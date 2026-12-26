"""The internal API and its credential, the unsubscribe endpoints, and what must not leak."""
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.automation import credential, unsubscribe, unsubscribe_routes
from app.config import DEV_UNSUBSCRIBE_SECRET, Settings, settings
from app.main import app as public_app
from app.queue import EMAIL_QUEUE, redis_client
from automation_helpers import D, H, set_up, visit, zone_where_it_is
from booking_factories import add_customer
from outbox_helpers import make_salon, rows
from settings_helpers import SECRETS

DUE = "/internal/automation/due"
MESSAGES = "/internal/automation/messages"


@pytest.fixture()
def owner_db(owner_engine):
    """The credential table, empty before and after."""
    with owner_engine.begin() as c:
        c.execute(text("DELETE FROM service_credentials"))
    yield owner_engine
    with owner_engine.begin() as c:
        c.execute(text("DELETE FROM service_credentials"))


@pytest.fixture()
def key(owner_db):
    with owner_db.begin() as c:
        return credential.create(c)


@pytest.fixture()
def internal(owner_engine):
    from app.internal_main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def salon(owner_engine, app_engine, make_tenant, make_user, add_member):
    salon = make_salon(owner_engine, app_engine, make_tenant, make_user, add_member)
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    set_up(
        owner_engine, salon, timezone=zone_where_it_is(10), review_link="https://g.page/r/asha",
        review_requests_since=long_ago, no_show_emails_since=long_ago,
    )
    return salon


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def works(internal, token):
    return internal.get(f"{DUE}/reminder", headers=bearer(token)).status_code == 200


# --- the credential ----------------------------------------------------------------------------

def test_calls_need_a_valid_credential(internal, key, member):
    body = {"kind": "reminder", "tenant_id": str(uuid.uuid4()), "booking_id": str(uuid.uuid4())}
    user = member("owner").headers
    for headers in ({}, bearer("wrong"), bearer(key + "x"), {"Authorization": f"Basic {key}"}, user):
        for r in (internal.get(f"{DUE}/reminder", headers=headers), internal.post(MESSAGES, json=body, headers=headers)):
            assert (r.status_code, r.json()) == (401, {"detail": "invalid service credential"})
    assert works(internal, key)


def test_the_credential_does_not_open_the_public_api(api, key):
    assert api.get("/bookings", headers=bearer(key)).status_code == 401


def test_expired_and_revoked_credentials_are_refused(internal, owner_db, key):
    with owner_db.begin() as c:
        c.execute(text("UPDATE service_credentials SET expires_at = now() - interval '1 second'"))
    assert not works(internal, key)
    with owner_db.begin() as c:
        c.execute(text("UPDATE service_credentials SET expires_at = NULL"))
    assert works(internal, key)
    with owner_db.begin() as c:
        assert credential.revoke(c, "all") == 1
    assert not works(internal, key)


def test_rotation_keeps_the_old_one_for_the_overlap(internal, owner_db, key):
    with owner_db.begin() as c:
        new = credential.rotate(c, 24)
    assert works(internal, key) and works(internal, new)
    with owner_db.begin() as c:
        newest = credential.rotate(c, 0)
    assert not works(internal, key) and not works(internal, new) and works(internal, newest)


def test_the_command_prints_the_token_alone_and_stores_its_hash(owner_db, capsys, internal):
    credential.main(["create"])
    out, err = capsys.readouterr()
    token = out.strip()
    assert out == token + "\n" and len(token) >= 40 and token not in err
    assert works(internal, token)
    with owner_db.connect() as c:
        stored = c.execute(text("SELECT * FROM service_credentials")).one()
    assert token not in str(stored) and stored.last_used_at is not None
    with pytest.raises(SystemExit, match="already exists"):
        credential.main(["create"])
    credential.main(["list"])
    assert "valid" in capsys.readouterr().out


@pytest.mark.parametrize(
    "sql", ["SELECT id FROM service_credentials", "INSERT INTO service_credentials (token_hash) VALUES (repeat('a', 64))",
            "UPDATE service_credentials SET revoked_at = NULL", "DELETE FROM service_credentials"]
)
def test_the_app_can_neither_read_nor_make_credentials(app_engine, sql):
    with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
        c.execute(text(sql))


# --- not on the public side -----------------------------------------------------------------------

def test_the_public_api_does_not_have_the_internal_routes(api, key):
    assert api.get(f"{DUE}/reminder", headers=bearer(key)).status_code == 404
    assert api.post(MESSAGES, json={}, headers=bearer(key)).status_code == 404
    schema = json.dumps(public_app.openapi())
    assert "/internal" not in schema and "one-click" not in schema


def test_the_internal_api_has_no_docs(internal):
    assert [internal.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 404]


# --- due and send ------------------------------------------------------------------------------------

PERSONAL = ("Priya", "priya", "@", "+91", "allergic", "Haircut", "Asha")


def test_the_whole_exchange_and_no_personal_data(internal, key, salon, owner_engine, caplog):
    """What n8n does: read each list, send each item back as it came."""
    caplog.set_level(logging.INFO)
    now = datetime.now(UTC)
    phoneless = {"customer_note": "allergic", "contact_name": "Priya Sharma"}
    ids = {
        "reminder": visit(owner_engine, salon, now + 20 * H, **phoneless),
        "review_request": visit(owner_engine, salon, now - 40 * H, status="completed", marked=now - 30 * H, **phoneless),
        "no_show": visit(owner_engine, salon, now - 44 * H, status="no_show", marked=now - 30 * H, **phoneless),
    }
    visit(owner_engine, salon, now + H, **phoneless)  # today, for the summary
    seen = []
    for kind in ("reminder", "review_request", "no_show", "daily_summary"):
        page = internal.get(f"{DUE}/{kind}", params={"limit": 500}, headers=bearer(key))
        [item] = [i for i in page.json()["items"] if i["tenant_id"] == str(salon.tid)]
        assert set(item) == {"kind", "tenant_id", "booking_id", "local_date"}
        assert item["booking_id"] == (str(ids[kind]) if kind in ids else None)
        body = {k: v for k, v in item.items() if v is not None}
        first = internal.post(MESSAGES, json=body, headers=bearer(key))
        assert first.status_code == 200 and first.json()["status"] == "accepted", first.text
        assert internal.post(MESSAGES, json=item, headers=bearer(key)).json() == first.json()
        seen += [page.text, first.text]
    refused = visit(owner_engine, salon, now + 20 * H + timedelta(hours=1), email=None, **phoneless)
    r = internal.post(MESSAGES, json={"kind": "reminder", "tenant_id": str(salon.tid), "booking_id": str(refused)}, headers=bearer(key))
    assert r.json()["reason"] == "no_email_address"
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("app.automation")]
    assert len(logged) == 13 and all("credential " in line for line in logged) and key not in str(logged)
    assert sum(str(salon.tid) in line for line in logged) == 9
    for output in [*seen, r.text, *logged]:
        assert not any(word in output for word in PERSONAL), output
    payloads = rows(salon, "SELECT payload FROM outbox_events WHERE event_type = 'message.requested'")
    assert len(payloads) == 4 and all(set(p.payload) == {"message_id", "kind"} for p in payloads)


def test_paging(internal, key, salon, owner_engine):
    now = datetime.now(UTC)
    mine = {str(visit(owner_engine, salon, now + 20 * H + i * H)) for i in range(3)}
    found, after = [], None
    while True:
        page = internal.get(f"{DUE}/reminder", params={"limit": 1, **({"after": after} if after else {})}, headers=bearer(key)).json()
        found += [i["booking_id"] for i in page["items"]]
        if not (after := page["next"]):
            break
    assert mine <= set(found) and len(found) == len(set(found))


def test_unknown_and_other_businesses_ids_look_the_same(internal, key, salon, owner_engine, make_tenant):
    booking = visit(owner_engine, salon, datetime.now(UTC) + 20 * H)
    tries = [(make_tenant(), booking), (salon.tid, uuid.uuid4()), (uuid.uuid4(), booking)]
    answers = [
        internal.post(MESSAGES, json={"kind": "reminder", "tenant_id": str(t), "booking_id": str(b)}, headers=bearer(key))
        for t, b in tries
    ]
    assert {(a.status_code, a.text) for a in answers} == {(404, '{"detail":"no such business or booking"}')}
    summary = {"kind": "daily_summary", "tenant_id": str(uuid.uuid4()), "local_date": "2027-01-01"}
    assert internal.post(MESSAGES, json=summary, headers=bearer(key)).status_code == 404


@pytest.mark.parametrize(
    "body",
    [{"kind": "reminder"}, {"kind": "reminder", "local_date": "2027-01-01"}, {"kind": "daily_summary", "booking_id": str(uuid.uuid4())},
     {"kind": "newsletter", "booking_id": str(uuid.uuid4())}, {"kind": "reminder", "booking_id": str(uuid.uuid4()), "to": "x@y.z"}],
)
def test_malformed_requests(internal, key, body):
    assert internal.post(MESSAGES, json={"tenant_id": str(uuid.uuid4()), **body}, headers=bearer(key)).status_code == 422


# --- unsubscribing ---------------------------------------------------------------------------------------

@pytest.fixture()
def token(salon):
    return unsubscribe.make_token(salon.tid, "priya@example.com")


def unsubscribed(salon):
    return [r.mailbox_hash for r in rows(salon, "SELECT mailbox_hash FROM email_unsubscribes")]


def test_the_page_checks_then_confirms(api, salon, token):
    assert api.post("/unsubscribe/check", json={"token": token}).json() == {"business_name": "Asha Hair"}
    assert unsubscribed(salon) == []
    for _ in range(2):
        r = api.post("/unsubscribe", json={"token": token})
        assert (r.status_code, r.json()) == (200, {"business_name": "Asha Hair"})
    assert unsubscribed(salon) == [unsubscribe.mailbox_hash("priya@example.com")]


def test_one_click_as_a_mail_provider_sends_it(api, salon, token):
    url = unsubscribe.headers(token)["List-Unsubscribe"].strip("<>").removeprefix(settings.api_public_url)
    # More often than the limit, in both encodings the standard allows: always a plain 200.
    for n in range(unsubscribe_routes.ONE_CLICK_PER_TOKEN.max + 3):
        body = {"files": {"List-Unsubscribe": (None, "One-Click")}} if n % 2 else {"data": {"List-Unsubscribe": "One-Click"}}
        r = api.post(url, follow_redirects=False, **body)
        assert (r.status_code, r.text) == (200, "")
    assert len(unsubscribed(salon)) == 1


def test_one_click_has_no_limit_per_ip(api, salon):
    tokens = [unsubscribe.make_token(salon.tid, f"p{n}@example.com") for n in range(unsubscribe_routes.PAGE_PER_IP.max + 5)]
    assert {api.post("/unsubscribe/one-click", params={"t": t}).status_code for t in tokens} == {200}
    assert len(unsubscribed(salon)) == len(tokens)


def test_a_failed_one_click_can_be_repeated(owner_engine, salon, token, monkeypatch):
    """Only completed ones count towards the limit, so a provider's retries do not use it up."""
    with TestClient(public_app, raise_server_exceptions=False) as client:
        with monkeypatch.context() as m:
            m.setattr(unsubscribe, "record", lambda *a: 1 / 0)
            for _ in range(8):
                assert client.post("/unsubscribe/one-click", params={"t": token}).status_code == 500
        assert client.post("/unsubscribe/one-click", params={"t": token}).status_code == 200
    assert len(unsubscribed(salon)) == 1


def test_opening_the_one_click_address_changes_nothing(api, salon, token):
    r = api.get("/unsubscribe/one-click", params={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{settings.app_base_url}/unsubscribe#t={token}"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert unsubscribed(salon) == []


def test_only_our_own_tokens_work(api, salon, token, monkeypatch):
    changed = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
    with monkeypatch.context() as m:
        m.setattr(settings, "unsubscribe_secret", "another secret of at least 32 bytes")
        foreign = unsubscribe.make_token(salon.tid, "priya@example.com")
    gone = unsubscribe.make_token(uuid.uuid4(), "priya@example.com")
    for bad in (changed, foreign, gone, "x" * 30, "ü" * 30):
        for r in (
            api.post("/unsubscribe", json={"token": bad}),
            api.post("/unsubscribe/check", json={"token": bad}),
            api.post("/unsubscribe/one-click", params={"t": bad}),
        ):
            assert (r.status_code, r.json()["code"]) == (400, "invalid_link")
    assert unsubscribed(salon) == []


def test_the_token_holds_no_address_and_survives_a_new_jwt_secret(salon, token, monkeypatch):
    import base64

    assert b"priya" not in base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    monkeypatch.setattr(settings, "jwt_secret", "a completely different secret, 32 bytes")
    assert unsubscribe.read_token(token).tenant_id == salon.tid


def test_the_access_log_hides_the_token(owner_engine, salon, token):
    """A real uvicorn: its access log would print the query string."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    try:
        url = f"http://127.0.0.1:{port}/unsubscribe/one-click?x=1&t={token}"
        for _ in range(150):
            try:
                assert urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=5).status == 200
                break
            except urllib.error.URLError:
                time.sleep(0.1)
    finally:
        process.terminate()
        output, _ = process.communicate(timeout=10)
    assert "POST /unsubscribe/one-click?x=1&t=[hidden] HTTP/1.1" in output
    assert token not in output and token[:20] not in output


# --- settings of the process ----------------------------------------------------------------------------------

PROD = {**SECRETS, "environment": "production", "email_provider": "resend", "resend_api_key": "k"}


def test_production_needs_the_secret_and_a_public_https_address():
    slash = Settings(**{**PROD, "api_public_url": "https://api.example.com/"})
    assert slash.api_public_url == "https://api.example.com"
    for change, message in (
        ({"unsubscribe_secret": DEV_UNSUBSCRIBE_SECRET}, "UNSUBSCRIBE_SECRET must be set"),
        ({"unsubscribe_secret": "short"}, "at least 32 bytes"),
        ({"api_public_url": "http://api.example.com"}, "API_PUBLIC_URL"),
    ):
        with pytest.raises(ValueError, match=message):
            Settings(**{**PROD, **change})


# --- the dashboard: settings, preview, outcome ------------------------------------------------------------------

@pytest.fixture()
def boss(member, salon):
    return member("owner", salon.tid).headers


def since(salon):
    return tuple(rows(salon, "SELECT review_requests_since, no_show_emails_since FROM tenants")[0])


def test_switch_times_move_only_on_a_real_change(api, salon, boss, owner_engine):
    set_up(owner_engine, salon, review_requests_since=None, no_show_emails_since=None)

    def patch(**body):
        r = api.patch("/booking-settings", json=body, headers=boss)
        assert r.status_code == 200, r.text
        return since(salon)

    both = {"review_request_emails": True, "no_show_emails": True}
    assert patch(review_request_emails=False, no_show_emails=False) == (None, None)
    on = patch(**both)
    assert None not in on
    assert patch(**both) == on
    assert patch(min_lead_minutes=30, review_link="https://g.page/r/new") == on
    assert patch(reminder_emails=False, **both) == on
    review_off = patch(review_request_emails=False)
    assert review_off == (None, on[1])
    again = patch(review_request_emails=True)
    assert again[0] > on[0] and again[1] == on[1]


def test_review_requests_need_a_link(api, salon, boss, owner_engine):
    set_up(owner_engine, salon, review_requests_since=None, review_link=None)

    def patch(**body):
        r = api.patch("/booking-settings", json=body, headers=boss)
        return r.json().get("code", r.status_code)

    assert patch(review_request_emails=True) == "review_link_required"
    assert patch(review_request_emails=True, review_link="https://g.page/r/x") == 200
    assert patch(review_link=None) == "review_link_required"
    assert patch(review_link=None, review_request_emails=False) == 200
    with pytest.raises(DBAPIError, match="tenants_review_needs_link"):
        set_up(owner_engine, salon, review_requests_since=datetime.now(UTC))


@pytest.mark.parametrize(
    "link",
    ["http://g.page/r/x", "javascript:alert(1)", "g.page/r/x", "https://", "https:///", "https://user@evil.example/",
     "https://google.com:pw@evil.example/", "https://google.com%40x@evil.example", "https://@evil.example", "https://a.example/\nx",
     "https://a.example/\u202ex", "https://a.example/\u0000", "https://a.example\\@b.example", "https://a b.example", "https://localhost/",
     "https://a.example/" + "x" * 500],
)
def test_bad_review_links_are_refused(api, salon, boss, link):
    assert api.patch("/booking-settings", json={"review_link": link}, headers=boss).status_code == 422
    assert api.get("/booking-settings/automations/review_request/preview", params={"review_link": link}, headers=boss).status_code == 422


def test_preview_shows_the_real_host(api, salon, boss):
    def preview(kind, **params):
        r = api.get(f"/booking-settings/automations/{kind}/preview", params=params, headers=boss)
        assert r.status_code == 200, r.text
        return r.json()

    assert preview("review_request")["review_host"] == "g.page"
    # Cyrillic "o": looks like google.com, is not.
    lookalike = preview("review_request", review_link="https://g\u043e\u043egle.com/r")
    assert lookalike["review_host"] == "xn--ggle-55da.com" and "https://xn--ggle-55da.com/r" in lookalike["text"]
    for kind in ("reminder", "no_show", "daily_summary"):
        shown = preview(kind)
        assert shown["review_host"] is None and "Asha Hair" in shown["text"] and "$" not in shown["text"]


def test_preview_is_for_managers_and_sends_nothing(api, salon, boss, member):
    before = redis_client().llen(EMAIL_QUEUE)
    path = "/booking-settings/automations/reminder/preview"
    assert api.get(path, headers=member("manager", salon.tid).headers).status_code == 200
    assert api.get(path, headers=member("staff", salon.tid).headers).status_code == 403
    assert api.get(path).status_code == 401
    assert redis_client().llen(EMAIL_QUEUE) == before and rows(salon, "SELECT 1 FROM automated_messages") == []


def test_only_owners_and_managers_change_an_outcome(api, salon, boss, member, owner_engine):
    now = datetime.now(UTC)
    staff = member("staff", salon.tid)
    with owner_engine.begin() as c:
        c.execute(text("UPDATE staff_members SET user_id = :u WHERE id = :s"), {"u": staff.user_id, "s": salon.staff})
    booking = visit(owner_engine, salon, now - 3 * H)

    def mark(status, headers):
        r = api.post(f"/bookings/{booking}/status", json={"status": status}, headers=headers)
        return r.json().get("code") or (r.json()["status"], r.json()["follow_up_sent"])

    assert mark("completed", staff.headers) == ("completed", False)
    assert mark("no_show", staff.headers) == "invalid_transition"
    assert mark("no_show", member("manager", salon.tid).headers) == ("no_show", False)
    assert mark("completed", boss) == ("completed", False)
    assert mark("completed", boss) == "invalid_transition"
    with owner_engine.begin() as c:
        c.execute(
            text("INSERT INTO automated_messages (tenant_id, kind, booking_id, status, attempted_at) "
                 "VALUES (:t, 'review_request', :b, 'accepted', now())"), {"t": salon.tid, "b": booking},
        )
    assert mark("no_show", boss) == "follow_up_sent"
    assert api.get(f"/bookings/{booking}", headers=boss).json()["follow_up_sent"] is True


def test_a_cancelled_booking_has_no_outcome_to_change(api, salon, boss, owner_engine):
    now = datetime.now(UTC)
    booking = visit(owner_engine, salon, now - D, status="cancelled", cancelled_at=now, cancelled_by="user",
                    customer=add_customer(salon.engine, salon.tid))
    r = api.post(f"/bookings/{booking}/status", json={"status": "completed"}, headers=boss)
    assert r.json()["code"] == "invalid_transition"


def test_every_template_mentions_nothing_personal():
    from app.email.render import TEMPLATES

    for name in ("booking_reminder", "booking_reminder_no_link", "review_request", "no_show_follow_up",
                 "no_show_follow_up_no_link", "owner_daily_summary"):
        for ending in ("txt", "html"):
            used = set(re.findall(r"\$(\w+)", (TEMPLATES / f"{name}.{ending}").read_text(encoding="utf-8")))
            assert not used & {"customer_name", "customer_phone", "customer_email", "customer_note", "note"}
