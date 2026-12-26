"""Booking emails: who gets one, when it is not sent, what it says, and never two."""
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.booking import emails, limits, service
from app.booking.errors import InvalidLink
from app.db import tenant_session
from app.email.providers import AlreadyAcceptedError, PermanentEmailError, TransientEmailError
from app.email.worker import DEAD, DELAYED, PROCESSING, EmailWorker
from app.publisher.publisher import Publisher
from app.queue import EMAIL_QUEUE, redis_client
from booking_factories import add_customer
from outbox_helpers import NINE, FakeProvider, book, cancel, drain, log_of, make_salon, rows, worker

PRIYA = "priya@example.com"


@pytest.fixture(autouse=True)
def clean_queues(owner_engine):
    with owner_engine.begin() as c:
        c.execute(text("UPDATE outbox_deliveries SET status = 'delivered' WHERE status = 'pending'"))
    redis_client().delete(EMAIL_QUEUE, PROCESSING, DELAYED, DEAD)


@pytest.fixture()
def new_salon(owner_engine, app_engine, make_tenant, make_user, add_member):
    return lambda **kw: make_salon(owner_engine, app_engine, make_tenant, make_user, add_member, **kw)


@pytest.fixture()
def salon(new_salon):
    return new_salon()


@pytest.fixture()
def provider():
    return FakeProvider()


@pytest.fixture()
def send(provider):
    """Publish everything due and let the worker empty its queue."""

    def _send():
        while Publisher().run_once():
            pass
        return drain(worker(provider))

    return _send


def update(owner_engine, sql, **params):
    with owner_engine.begin() as c:
        c.execute(text(sql), params)


def token_in(message):
    return re.search(r"#t=([\w-]+)", message.text).group(1)


# --- content ----------------------------------------------------------------------------

def test_confirmation_says_what_when_in_business_time_and_how_to_cancel(salon, send, provider):
    booking = book(salon, note="allergic to dye", name="Priya Sharma", phone="+919876543210")
    send()
    [mail] = provider.to(PRIYA)
    local = NINE + timedelta(hours=5, minutes=30)
    assert f"When: Monday, {local.day} {local:%B %Y}, 9:00 am – 9:45 am, Kolkata time (GMT+5:30)" in mail.text
    assert "Your booking with Asha Hair is confirmed." in mail.text and "Service: Haircut" in mail.text
    with tenant_session(salon.tid, bind=salon.engine) as s:
        assert service.booking_for_link(s, token_in(mail)).id == booking.id
    for body in (mail.text, mail.html):
        assert not any(x in body for x in ("allergic", "9876543210", "Sharma"))


def test_the_emailed_link_cancels_once_and_the_cancellation_is_emailed(salon, send, provider):
    book(salon)
    send()
    token = token_in(provider.to(PRIYA)[0])
    with tenant_session(salon.tid, bind=salon.engine) as s:
        service.cancel_with_link(s, token, now=datetime.now(UTC), reason="secret reason")
    with pytest.raises(InvalidLink), tenant_session(salon.tid, bind=salon.engine) as s:
        service.booking_for_link(s, token)
    send()
    mail = provider.to(PRIYA)[1]
    assert mail.subject == "Your booking is cancelled"
    assert "Your booking with Asha Hair is cancelled, as you asked." in mail.text
    assert not any("secret reason" in m.text + m.html for m in provider.inbox)


def test_a_business_that_cancels_says_so(salon, send, provider):
    cancel(salon, book(salon), user_id=salon.owner)
    send()
    assert [m.subject for m in provider.inbox] == ["Your booking is cancelled"]  # nothing to the owner who did it
    assert "Asha Hair has cancelled your booking." in provider.inbox[0].text


def test_only_the_hash_of_the_emailed_token_is_stored(salon, send, provider):
    book(salon)
    send()
    token = token_in(provider.to(PRIYA)[0])
    stored = rows(salon, "SELECT token_hash FROM booking_links")
    assert len(stored) == 1 and stored[0].token_hash == service.hash_token(token)
    assert token not in str(log_of(salon))


def test_no_link_when_the_public_page_is_off(salon, send, provider, owner_engine):
    book(salon)
    update(owner_engine, "UPDATE tenants SET public_booking_enabled = false WHERE id = :t", t=salon.tid)
    send()
    [mail] = provider.to(PRIYA)
    assert "http" not in mail.text and "please contact Asha Hair directly" in mail.text
    assert rows(salon, "SELECT 1 FROM booking_links") == []


def test_past_the_cutoff_the_email_does_not_promise_online_cancelling(salon, send, provider, owner_engine):
    book(salon)
    update(
        owner_engine, "UPDATE tenants SET cancel_cutoff_minutes = 10080, booking_horizon_days = 7 WHERE id = :t", t=salon.tid
    )
    clock = (NINE - timedelta(days=2)).timestamp()
    Publisher().run_once()
    drain(worker(provider, clock=lambda: clock))
    assert "It is too late to cancel online." in provider.to(PRIYA)[0].text


@pytest.mark.parametrize(
    "timezone,start,expected",
    [
        ("Europe/London", datetime(2027, 3, 27, 10, 0, tzinfo=UTC), "Saturday, 27 March 2027, 10:00 am – 11:00 am, London time (GMT)"),
        ("Europe/London", datetime(2027, 3, 29, 10, 0, tzinfo=UTC), "Monday, 29 March 2027, 11:00 am – 12:00 pm, London time (GMT+1)"),
        ("America/New_York", datetime(2027, 1, 4, 4, 30, tzinfo=UTC), "Sunday, 3 January 2027, 11:30 pm – 12:30 am, New York time (GMT-5)"),
        ("America/St_Johns", datetime(2027, 1, 4, 15, 30, tzinfo=UTC), "Monday, 4 January 2027, 12:00 pm – 1:00 pm, St Johns time (GMT-3:30)"),
    ],
)
def test_when_uses_the_offset_of_that_date(timezone, start, expected):
    assert emails.when(start, start + timedelta(hours=1), timezone) == expected


def test_names_cannot_become_links_or_markup(salon, send, provider, owner_engine):
    evil = "Locked http://evil.com <b>now</b>\nBcc: x@evil.com"
    book(salon, name=evil)
    update(owner_engine, "UPDATE tenants SET name = :n WHERE id = :t", n=evil, t=salon.tid)
    update(owner_engine, "UPDATE services SET name = :n WHERE tenant_id = :t", n=evil, t=salon.tid)
    update(owner_engine, "UPDATE staff_members SET name = :n WHERE tenant_id = :t", n=evil, t=salon.tid)
    send()
    assert len(provider.inbox) == 2
    for mail in provider.inbox:
        assert "evil.com" not in mail.text + mail.html + mail.subject
        assert "<b>" not in mail.html and "\nBcc" not in mail.text


# --- to whom ---------------------------------------------------------------------------------

def test_a_public_booking_never_uses_the_stored_address(salon, send, provider):
    add_customer(salon.engine, salon.tid, phone="+919876543210", email="stored@example.com")
    book(salon, email=None, phone="+919876543210")
    send()
    assert provider.to("stored@example.com") == []
    book(salon, email="typed@example.com", phone="+919876543210", hour=1)
    send()
    assert len(provider.to("typed@example.com")) == 1 and provider.to("stored@example.com") == []


def test_public_answers_are_the_same_with_and_without_a_stored_address(api, salon):
    add_customer(salon.engine, salon.tid, phone="+919876543210", email="stored@example.com")
    [slug] = rows(salon, "SELECT slug FROM tenants")
    answers = []
    for hour, phone in enumerate(["+919876543210", "+919876543211"]):
        r = api.post(
            f"/public/{slug.slug}/bookings",
            json={
                "service_id": str(salon.service),
                "start_at": (NINE + timedelta(hours=hour)).isoformat(),
                "customer": {"name": "P", "phone": phone},
            },
            headers={"Idempotency-Key": f"key-for-the-test-{hour}"},
        )
        assert r.status_code == 201, r.text
        assert "stored" not in r.text and "email" not in r.text
        answers.append(set(r.json()))
    assert answers[0] == answers[1]


@pytest.mark.parametrize("given,to", [(None, "stored@example.com"), ("other@example.com", "other@example.com")])
def test_a_staff_booking_uses_the_given_address_else_the_stored_one(salon, send, provider, given, to):
    customer = add_customer(salon.engine, salon.tid, email="stored@example.com")
    book(salon, source="staff", customer_id=customer, contact_email=given)
    send()
    assert [m.to for m in provider.inbox] == [to]


def test_staff_can_switch_the_emails_off_for_one_booking(salon, send, provider):
    customer = add_customer(salon.engine, salon.tid, email="stored@example.com")
    cancel(salon, book(salon, source="staff", customer_id=customer, email_customer=False))
    assert send() == ["skipped", "skipped"]
    assert provider.calls == []


def test_no_address_is_skipped_cleanly(salon, send, provider):
    book(salon, email=None, source="staff")
    assert send() == ["skipped"]
    assert provider.calls == [] and log_of(salon) == [] and redis_client().llen(DEAD) == 0


def test_no_customer_emails_until_an_owner_has_confirmed_their_address(new_salon, send, provider, api):
    salon = new_salon(verified=False)
    [slug] = rows(salon, "SELECT slug FROM tenants")
    assert api.get(f"/public/{slug.slug}").json()["emails_customers"] is False
    book(salon)
    assert send() == ["skipped"]  # and no job for the unverified owner
    assert provider.calls == []
    assert [(r.status, r.last_error) for r in log_of(salon)] == [("skipped", "no owner has confirmed their email address")]


def test_the_public_page_learns_only_yes_or_no(salon, api):
    [slug] = rows(salon, "SELECT slug FROM tenants")
    r = api.get(f"/public/{slug.slug}")
    assert r.json()["emails_customers"] is True
    assert salon.owner_email not in r.text


def test_a_verified_manager_is_not_enough(new_salon, make_user, add_member, owner_engine, api):
    salon = new_salon(verified=False)
    manager = make_user()
    add_member(salon.tid, manager, "manager")
    update(owner_engine, "UPDATE users SET email_verified_at = now() WHERE id = :u", u=manager)
    [slug] = rows(salon, "SELECT slug FROM tenants")
    assert api.get(f"/public/{slug.slug}").json()["emails_customers"] is False


# --- owners -------------------------------------------------------------------------------------

def test_every_confirmed_owner_gets_one_and_nobody_else(salon, send, provider, make_user, add_member, owner_engine):
    second, unverified, manager = make_user("second@example.com"), make_user("un@example.com"), make_user("m@example.com")
    for user, role in ((second, "owner"), (unverified, "owner"), (manager, "manager")):
        add_member(salon.tid, user, role)
    update(owner_engine, "UPDATE users SET email_verified_at = now() WHERE id IN (:a, :b)", a=second, b=manager)
    booking = book(salon, email=None, name="Priya", note="private")
    send()
    assert sorted(m.to for m in provider.inbox) == sorted(["second@example.com", salon.owner_email])
    mail = provider.to("second@example.com")[0]
    assert "Customer: Priya" in mail.text and f"/dashboard/bookings?booking={booking.id}" in mail.text
    assert "private" not in mail.text


def test_the_owner_switch_is_read_when_publishing_and_again_when_sending(salon, send, provider, owner_engine):
    switch = "UPDATE tenants SET owner_booking_emails = :on WHERE id = :t"
    update(owner_engine, switch, on=False, t=salon.tid)
    book(salon, email=None)
    assert send() == ["skipped"]  # the customer's; no owner job at all
    update(owner_engine, switch, on=True, t=salon.tid)
    book(salon, email=None, hour=1)
    Publisher().run_once()
    update(owner_engine, switch, on=False, t=salon.tid)
    assert drain(worker(provider)) == ["skipped", "skipped"]
    assert provider.calls == []


def test_a_former_owner_gets_nothing(salon, provider, owner_engine):
    book(salon, email=None)
    Publisher().run_once()
    update(owner_engine, "UPDATE memberships SET role = 'manager' WHERE user_id = :u", u=salon.owner)
    drain(worker(provider))
    assert provider.calls == []


def test_an_owner_hears_when_someone_else_cancels_an_online_booking(salon, send, provider, make_user, add_member):
    colleague = make_user()
    add_member(salon.tid, colleague, "manager")
    booking = book(salon, email=None)
    send()
    cancel(salon, booking, user_id=colleague)
    send()
    mail = provider.to(salon.owner_email)[1]
    assert mail.subject == "A booking was cancelled" and "Someone on your team cancelled" in mail.text


# --- checked again before sending -----------------------------------------------------------------

def test_cancelled_before_the_confirmation_goes_out(salon, send, provider):
    booking = book(salon)
    Publisher().run_once()  # the confirmation is already queued
    cancel(salon, booking, by_customer=True)
    send()
    assert [m.subject for m in provider.to(PRIYA)] == ["Your booking is cancelled"]
    assert [m.subject for m in provider.to(salon.owner_email)] == ["A booking was cancelled"]


def test_cancelled_between_two_attempts(salon, provider):
    booking = book(salon, source="staff")
    Publisher().run_once()
    provider.fail = TransientEmailError("503")
    w = worker(provider)
    assert w.run_once(timeout=0.01) == "retry"
    assert "priya" not in str(redis_client().zrange(DELAYED, 0, -1))  # a waiting retry holds no address
    cancel(salon, booking)
    provider.fail = None
    w.clock = lambda: datetime.now(UTC).timestamp() + 60
    assert w.run_once(timeout=0.01) == "skipped"
    assert provider.inbox == []


def test_nothing_is_sent_once_the_booking_has_started(salon, provider):
    book(salon)
    Publisher().run_once()
    assert drain(worker(provider, clock=lambda: NINE.timestamp() + 1)) == ["skipped", "skipped"]
    assert provider.calls == []


# --- at most one --------------------------------------------------------------------------------------

def test_worker_crash_after_sending_repeats_the_same_key_and_body(salon, provider, monkeypatch):
    book(salon, source="staff")
    Publisher().run_once()
    w = worker(provider)

    class Killed(BaseException):
        pass

    def die(*args, **kwargs):
        raise Killed

    raw = redis_client().lrange(EMAIL_QUEUE, 0, -1)[0]
    monkeypatch.setattr(w.r, "set", die)  # sent, but the process dies before noting it
    with pytest.raises(Killed):
        w.run_once(timeout=0.01)
    monkeypatch.undo()
    redis_client().lpush(PROCESSING, raw)  # where a real crash leaves the job
    assert [r.status for r in log_of(salon)] == ["sending"]

    w = worker(provider)
    assert w.recover() == 1
    assert drain(w) == ["sent"]
    first, second = provider.calls
    assert first == second  # key, address, subject and both bodies
    assert len(provider.inbox) == 1
    assert len(rows(salon, "SELECT 1 FROM booking_links")) == 1


def test_a_changed_body_refused_by_the_provider_counts_as_sent(salon, provider):
    book(salon, source="staff")
    Publisher().run_once()
    provider.fail = AlreadyAcceptedError("409")
    assert drain(worker(provider)) == ["sent"]
    assert [r.status for r in log_of(salon)] == ["sent"]
    assert redis_client().zcard(DELAYED) == redis_client().llen(DEAD) == 0


@pytest.mark.parametrize("hours,outcome,inbox", [(22.9, "sent", 1), (23.1, "dead", 1)])
def test_the_23_hours_count_from_the_first_attempt(salon, provider, owner_engine, hours, outcome, inbox):
    """The provider accepted the first attempt but its answer was lost. Later it forgets the key."""
    book(salon, source="staff")
    Publisher().run_once()
    provider.fail_after_accepting = TransientEmailError("timeout")
    w = worker(provider)
    assert w.run_once(timeout=0.01) == "retry"
    [row] = log_of(salon)
    assert row.first_attempt_at is not None
    w.clock = lambda: (datetime.now(UTC) + timedelta(hours=hours)).timestamp()
    assert w.run_once(timeout=0.01) == outcome
    assert len(provider.calls) == (2 if outcome == "sent" else 1)
    assert len(provider.inbox) == inbox
    assert log_of(salon)[0].status == outcome


def test_the_first_attempt_is_on_record_before_the_provider_is_called(salon):
    book(salon, source="staff")
    Publisher().run_once()
    seen = []

    class Looking(FakeProvider):
        def send(self, message):
            seen.extend((r.status, r.first_attempt_at is not None) for r in log_of(salon))
            return super().send(message)

    drain(worker(Looking()))
    assert seen == [("sending", True)]


def test_an_email_never_attempted_may_go_out_days_late(salon, provider, owner_engine):
    book(salon, source="staff")
    update(owner_engine, "UPDATE outbox_events SET created_at = now() - interval '5 days' WHERE tenant_id = :t", t=salon.tid)
    Publisher().run_once()
    assert drain(worker(provider)) == ["sent"]


def test_a_database_failure_while_preparing_is_retried(salon, provider, monkeypatch):
    book(salon, source="staff")
    Publisher().run_once()

    def broken(*args):
        raise RuntimeError("database restarting")

    monkeypatch.setattr(emails, "prepare", broken)
    assert drain(worker(provider)) == ["retry"]
    assert log_of(salon) == [] and redis_client().zcard(DELAYED) == 1


def test_a_permanent_error_is_dead_and_on_record(salon, provider):
    book(salon, source="staff")
    Publisher().run_once()
    provider.fail = PermanentEmailError("bad address")
    assert drain(worker(provider)) == ["dead"]
    assert [(r.status, r.recipient, r.last_error) for r in log_of(salon)] == [("dead", PRIYA, "bad address")]


def test_malformed_booking_jobs_are_dead_lettered(provider):
    w = EmailWorker(provider)
    assert w.process('{"id": "x", "kind": "booking_email", "payload": {}}') == "dead"


# --- limits --------------------------------------------------------------------------------------------

@pytest.fixture()
def two_a_day(monkeypatch):
    monkeypatch.setattr(emails, "CUSTOMER_EMAILS_PER_ADDRESS", limits.Limit("booking:email:customer", max=2, window=86400))


def test_the_limit_counts_one_mailbox_across_businesses(new_salon, send, provider, two_a_day):
    a, b = new_salon(), new_salon()
    book(a, email="victim@example.com")
    book(b, email="Victim+1@example.com")
    send()
    book(b, email="victim+2@example.com", hour=1)
    outcomes = send()
    customer_mail = [m for m in provider.inbox if "ictim" in m.to]
    assert len(customer_mail) == 2 and "skipped" in outcomes
    assert any("daily limit" in (r.last_error or "") for r in log_of(b))
    assert len(provider.to(b.owner_email)) == 2  # owners have their own, higher limit
    book(a, email="someone-else@example.com", hour=2)
    send()
    assert len(provider.to("someone-else@example.com")) == 1


def test_a_cancellation_by_the_business_is_sent_over_the_limit(new_salon, send, provider, two_a_day):
    salon, attacker = new_salon(), new_salon()
    booking = book(salon, email="victim@example.com", source="staff")
    book(attacker, email="victim@example.com")
    book(attacker, email="victim@example.com", hour=1)
    send()
    assert len(provider.to("victim@example.com")) == 2  # used up
    cancel(salon, booking, user_id=salon.owner)
    send()
    assert provider.to("victim@example.com")[-1].subject == "Your booking is cancelled"
    assert len(provider.to("victim@example.com")) == 3


def test_a_cancellation_by_the_customer_is_limited(salon, send, provider, two_a_day):
    first, _ = book(salon, email="v@example.com"), book(salon, email="v@example.com", hour=1)
    send()
    cancel(salon, first, by_customer=True)
    send()
    assert len(provider.to("v@example.com")) == 2


def test_failed_attempts_do_not_use_up_the_limit(salon, send, provider, two_a_day):
    provider.fail = PermanentEmailError("down")
    for hour in range(3):
        book(salon, email="v@example.com", hour=hour)
    send()
    provider.fail = None
    book(salon, email="v@example.com", hour=4)
    send()
    assert len(provider.to("v@example.com")) == 1


@pytest.mark.parametrize(
    "address,expected",
    [
        ("Priya@Example.com", "priya@example.com"),
        ("priya+x+y@example.com", "priya@example.com"),
        ("p.r.iya+x@googlemail.com", "priya@gmail.com"),
        ("p.riya@example.com", "p.riya@example.com"),
        ("+x@example.com", "+x@example.com"),
    ],
)
def test_mailbox(address, expected):
    assert limits.mailbox(address) == expected
