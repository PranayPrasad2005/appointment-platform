"""Automated messages: when each is due, why it is refused, and never two."""
import threading
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.automation import rules, service, unsubscribe
from app.booking import limits
from app.booking import service as bookings
from app.booking.errors import FollowUpSent, NotFound
from app.db import scoped_session, tenant_session
from app.email.providers import TransientEmailError
from app.email.worker import DEAD, DELAYED, PROCESSING
from app.publisher.publisher import Publisher
from app.queue import EMAIL_QUEUE, redis_client
from automation_helpers import D, H, PRIYA, ask, at, deliver, set_up, visit, zone_where_it_is
from booking_factories import add_customer
from outbox_helpers import FakeProvider, drain, log_of, make_salon, rows, worker

LONDON = "Europe/London"
MIN = timedelta(minutes=1)
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)
LINK = "https://g.page/r/asha/review"


@pytest.fixture(autouse=True)
def clean_queues(owner_engine):
    with owner_engine.begin() as c:
        c.execute(text("UPDATE outbox_deliveries SET status = 'delivered' WHERE status = 'pending'"))
    redis_client().delete(EMAIL_QUEUE, PROCESSING, DELAYED, DEAD)


@pytest.fixture()
def new_salon(owner_engine, app_engine, make_tenant, make_user, add_member):
    def _new(zone="Asia/Kolkata", **kw):
        salon = make_salon(owner_engine, app_engine, make_tenant, make_user, add_member, **kw)
        set_up(owner_engine, salon, timezone=zone, review_link=LINK, review_requests_since=LONG_AGO, no_show_emails_since=LONG_AGO)
        return salon

    return _new


@pytest.fixture()
def salon(new_salon):
    return new_salon()


@pytest.fixture()
def provider():
    return FakeProvider()


@pytest.fixture()
def add(owner_engine):
    return lambda salon, start, **kw: visit(owner_engine, salon, start, **kw)


def due_ids(salon, kind):
    """This salon's part of a due list, read page by page."""
    found, after = [], None
    while True:
        with scoped_session(bind=salon.engine) as s:
            page = service.due(s, kind, 2, after)
        found += [r[1] for r in page if r.tenant_id == salon.tid]
        if len(page) < 2:
            return found
        after = page[-1].tenant_id if kind == "daily_summary" else page[-1].booking_id


def reason(answer):
    return answer.reason or answer.status


# --- reminders ------------------------------------------------------------------------------

START = datetime(2027, 1, 13, 5, 30, tzinfo=UTC)  # Wednesday 11:00 in Kolkata


@pytest.mark.parametrize(
    "before,expected",
    [
        (24 * H + MIN, "too_early"),
        (24 * H, "accepted"),
        (2 * H + MIN, "accepted"),  # late, after an outage
        (2 * H - MIN, "too_late"),
        (-H, "too_late"),
    ],
)
def test_reminder_window(salon, add, before, expected):
    assert reason(ask(salon, "reminder", add(salon, START), START - before)) == expected


@pytest.mark.parametrize("ahead,expected", [(24 * H, "accepted"), (24 * H - MIN, "booked_too_late")])
def test_no_reminder_for_a_booking_made_less_than_24_hours_ahead(salon, add, ahead, expected):
    booking = add(salon, START, created=START - ahead)
    assert reason(ask(salon, "reminder", booking, START - 20 * H)) == expected


def test_reminder_email(salon, add, provider):
    booking = add(salon, START, contact_name="Priya Sharma", customer_note="allergic")
    now = START - 24 * H
    ask(salon, "reminder", booking, now)
    assert deliver(provider, now) == ["sent"]
    [mail] = provider.inbox
    assert mail.to == PRIYA and "Wednesday, 13 January 2027, 11:00 am" in mail.text and "/manage#t=" in mail.text
    assert mail.headers == {} and "unsubscribe" not in mail.text.lower()
    assert not any(x in mail.text + mail.html for x in ("Sharma", "allergic"))


def test_due_reminders(salon, add):
    now = datetime.now(UTC)
    wanted = {add(salon, now + 23 * H), add(salon, now + 2 * H + 5 * MIN)}
    add(salon, now + 25 * H)
    add(salon, now + 2 * H - 60 * MIN)
    add(salon, now + 20 * H, created=now)
    assert set(due_ids(salon, "reminder")) == wanted
    for booking in wanted:
        ask(salon, "reminder", booking)
    assert due_ids(salon, "reminder") == []


# --- follow-ups and quiet hours ---------------------------------------------------------------

@pytest.mark.parametrize(
    "marked,due",
    [
        ((2027, 1, 13, 10, 0), (2027, 1, 13, 12, 0)),
        ((2027, 1, 13, 18, 59), (2027, 1, 13, 20, 59)),
        ((2027, 1, 13, 19, 0), (2027, 1, 14, 9, 0)),  # 21:00 is already quiet
        ((2027, 1, 13, 23, 30), (2027, 1, 14, 9, 0)),
        ((2027, 1, 13, 5, 0), (2027, 1, 13, 9, 0)),
        # London, spring forward: Sunday 28 March 2027, 01:00 becomes 02:00.
        ((2027, 3, 27, 20, 0), (2027, 3, 28, 9, 0)),
        ((2027, 3, 28, 0, 30), (2027, 3, 28, 9, 0)),
        # Autumn: Sunday 31 October 2027, 02:00 becomes 01:00.
        ((2027, 10, 30, 20, 0), (2027, 10, 31, 9, 0)),
    ],
)
def test_review_request_two_hours_after_marking_but_not_at_night(salon, owner_engine, add, marked, due):
    set_up(owner_engine, salon, timezone=LONDON)
    marked, due = at(LONDON, *marked), at(LONDON, *due)
    booking = add(salon, marked - 3 * H, status="completed", marked=marked)
    assert reason(ask(salon, "review_request", booking, due - MIN)) == "too_early"
    assert reason(ask(salon, "review_request", booking, due)) == "accepted"


@pytest.mark.parametrize(
    "marked,due",
    [
        ((2027, 1, 12, 10, 0), (2027, 1, 13, 9, 0)),
        ((2027, 3, 27, 18, 0), (2027, 3, 28, 9, 0)),
        ((2027, 10, 30, 18, 0), (2027, 10, 31, 9, 0)),
    ],
)
def test_no_show_follow_up_the_next_morning(salon, owner_engine, add, marked, due):
    set_up(owner_engine, salon, timezone=LONDON)
    marked, due = at(LONDON, *marked), at(LONDON, *due)
    booking = add(salon, marked - 2 * H, status="no_show", marked=marked)
    assert reason(ask(salon, "no_show", booking, due - MIN)) == "too_early"
    assert reason(ask(salon, "no_show", booking, due)) == "accepted"


@pytest.mark.parametrize("day", [(2027, 3, 28), (2027, 10, 31)])  # both London clock changes
@pytest.mark.parametrize("hour,minute,quiet", [(8, 59, True), (9, 0, False), (20, 59, False), (21, 0, True)])
def test_quiet_hours_on_the_days_the_clock_changes(salon, owner_engine, add, day, hour, minute, quiet):
    set_up(owner_engine, salon, timezone=LONDON)
    now = at(LONDON, *day, hour, minute)
    for kind, status in (("review_request", "completed"), ("no_show", "no_show")):
        booking = add(salon, now - (50 if kind == "no_show" else 55) * H, status=status, marked=now - 40 * H)
        assert reason(ask(salon, kind, booking, now)) == ("quiet_hours" if quiet else "accepted")


def test_a_follow_up_delayed_into_the_night_waits_for_the_morning(salon, owner_engine, add, provider):
    """Accepted at 20:59 on the eve of the spring change; the worker only gets to it at 21:05."""
    set_up(owner_engine, salon, timezone=LONDON)
    evening = at(LONDON, 2027, 3, 27, 20, 59)
    booking = add(salon, evening - 6 * H, status="completed", marked=evening - 4 * H)
    assert ask(salon, "review_request", booking, evening).status == "accepted"
    assert deliver(provider, evening + 6 * MIN) == ["waiting"]
    morning = at(LONDON, 2027, 3, 28, 9, 0)
    assert redis_client().zrange(DELAYED, 0, -1, withscores=True)[0][1] == morning.timestamp()
    assert deliver(provider, morning - MIN) == [] and provider.calls == []
    assert deliver(provider, morning) == ["sent"]
    assert [r.attempts for r in log_of(salon)] == [1]  # waiting is not an attempt


def test_a_failed_attempt_is_not_retried_at_night(salon, owner_engine, add, provider):
    set_up(owner_engine, salon, timezone=LONDON)
    evening = at(LONDON, 2027, 1, 13, 20, 59)
    ask(salon, "review_request", add(salon, evening - 6 * H, status="completed", marked=evening - 4 * H), evening)
    provider.fail = TransientEmailError("down")
    assert deliver(provider, evening) == ["retry"]
    provider.fail = None
    assert deliver(provider, evening + 2 * MIN) == ["waiting"]
    assert deliver(provider, at(LONDON, 2027, 1, 14, 9, 0)) == ["sent"]
    assert provider.calls[0] == provider.calls[1]  # the same body and headers


@pytest.mark.parametrize("kind,status", [("review_request", "completed"), ("no_show", "no_show")])
def test_due_follow_ups_by_day_and_none_at_night(salon, owner_engine, add, kind, status):
    now = datetime.now(UTC)
    set_up(owner_engine, salon, timezone=zone_where_it_is(14))
    wanted = add(salon, now - 40 * H, status=status, marked=now - 30 * H)
    add(salon, now - 5 * H, status=status, marked=now - H)  # too early
    add(salon, now - 9 * D, status=status, marked=now - 30 * H)  # the visit is too long ago
    add(salon, now - 45 * H, status=status, marked=None)  # marked before migration 0015
    assert due_ids(salon, kind) == [wanted]
    set_up(owner_engine, salon, timezone=zone_where_it_is(23))
    assert due_ids(salon, kind) == []


def test_switching_on_mails_no_backlog(salon, owner_engine, add):
    now = datetime.now(UTC)
    zone = zone_where_it_is(14)
    set_up(owner_engine, salon, timezone=zone, review_requests_since=now - H, no_show_emails_since=now - H)
    done = add(salon, now - 40 * H, status="completed", marked=now - 30 * H)
    missed = add(salon, now - 42 * H, status="no_show", marked=now - 30 * H)
    assert due_ids(salon, "review_request") == due_ids(salon, "no_show") == []
    assert reason(ask(salon, "review_request", done)) == reason(ask(salon, "no_show", missed)) == "switched_off"


NOON = datetime(2027, 1, 13, 6, 30, tzinfo=UTC)  # 12:00 in Kolkata


def completed(add, salon, **kw):
    return add(salon, kw.pop("start", NOON - 26 * H), status="completed", marked=NOON - 25 * H, **kw)


def missed(add, salon, **kw):
    return add(salon, kw.pop("start", NOON - 28 * H), status="no_show", marked=NOON - 25 * H, **kw)


def test_review_email_has_the_link_and_one_click_headers(salon, add, provider):
    ask(salon, "review_request", completed(add, salon), NOON)
    assert deliver(provider, NOON) == ["sent"]
    [mail] = provider.inbox
    token = mail.text.split("/unsubscribe#t=")[1].split()[0]
    assert LINK in mail.text and LINK in mail.html
    assert mail.headers == {
        "List-Unsubscribe": f"<http://localhost:8000/unsubscribe/one-click?t={token}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    assert unsubscribe.read_token(token) == unsubscribe.Subscription(salon.tid, unsubscribe.mailbox_hash(PRIYA))


def test_no_show_email_links_to_the_booking_page_if_it_is_on(salon, owner_engine, add, provider):
    ask(salon, "no_show", missed(add, salon), NOON)
    ask(salon, "no_show", missed(add, salon, start=NOON - 30 * H, email="b@example.com"), NOON)
    Publisher().run_once()
    w = worker(provider, clock=NOON.timestamp)
    assert w.run_once(0.01) == "sent"
    set_up(owner_engine, salon, public_booking_enabled=False)
    assert w.run_once(0.01) == "sent"
    first, second = provider.inbox
    assert "/book/salon-" in first.text and "/book/" not in second.text
    assert all("List-Unsubscribe" in m.headers for m in provider.inbox)


# --- once per customer in 90 days, and rebooked ---------------------------------------------------

def test_a_customer_is_asked_for_a_review_once_in_90_days(salon, owner_engine, add):
    customer = add_customer(salon.engine, salon.tid)
    first, second = (completed(add, salon, customer=customer, start=NOON - n * H) for n in (26, 28))
    assert ask(salon, "review_request", first, NOON).status == "accepted"
    refused = ask(salon, "review_request", second, NOON)
    assert (refused.status, refused.reason) == ("refused", "asked_recently") and refused.message_id
    # Final: the same answer after the 90 days are over.
    with owner_engine.begin() as c:
        c.execute(text("UPDATE automated_messages SET created_at = :old WHERE booking_id = :b"), {"old": NOON - 91 * D, "b": first})
    assert ask(salon, "review_request", second, NOON) == refused
    assert ask(salon, "review_request", completed(add, salon, customer=customer, start=NOON - 30 * H), NOON).status == "accepted"
    # Another customer is not affected.
    assert ask(salon, "review_request", completed(add, salon, start=NOON - 32 * H), NOON).status == "accepted"


def test_a_request_that_was_never_sent_does_not_count(salon, add, provider):
    customer = add_customer(salon.engine, salon.tid)
    first = completed(add, salon, customer=customer)
    ask(salon, "review_request", first, NOON)
    with tenant_session(salon.tid, bind=salon.engine) as s:
        bookings.set_status(s, first, "no_show", now=NOON, may_switch=True)
    assert deliver(provider, NOON) == ["skipped"]
    assert ask(salon, "review_request", completed(add, salon, customer=customer, start=NOON - 30 * H), NOON).status == "accepted"


def at_once(jobs):
    """Run them together; the results in order. Raises what any of them raised."""
    barrier, results = threading.Barrier(len(jobs)), [None] * len(jobs)

    def run(i):
        barrier.wait()
        try:
            results[i] = jobs[i]()
        except Exception as exc:
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(jobs))]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    for r in results:
        if isinstance(r, Exception):
            raise r
    return results


def test_two_visits_of_one_customer_at_the_same_moment_give_one_email(salon, add, provider):
    for round_ in range(5):
        customer = add_customer(salon.engine, salon.tid)
        email = f"round{round_}@example.com"
        ids = [completed(add, salon, customer=customer, email=email, start=NOON - (24 + 2 * round_ + i) * H) for i in range(2)]
        answers = at_once([lambda b=b: ask(salon, "review_request", b, NOON) for b in ids])
        assert sorted(reason(a) for a in answers) == ["accepted", "asked_recently"]
        deliver(provider, NOON)
        assert len(provider.to(email)) == 1


def test_no_follow_up_for_someone_who_rebooked(salon, add):
    customer = add_customer(salon.engine, salon.tid)
    booking = missed(add, salon, customer=customer)
    add(salon, NOON + 5 * D, customer=customer)
    refused = ask(salon, "no_show", booking, NOON)
    assert (refused.reason, refused.message_id is not None) == ("already_rebooked", True)


def test_rebooking_between_request_and_send_stops_the_follow_up(salon, add, provider):
    customer = add_customer(salon.engine, salon.tid)
    ask(salon, "no_show", missed(add, salon, customer=customer), NOON)
    add(salon, NOON + 5 * D, customer=customer)
    assert deliver(provider, NOON) == ["skipped"] and provider.calls == []
    assert log_of(salon)[0].last_error == "already_rebooked"


def test_a_past_or_cancelled_booking_is_not_a_rebooking(salon, add):
    customer = add_customer(salon.engine, salon.tid)
    add(salon, NOON - 3 * H, customer=customer)
    add(salon, NOON + 5 * D, customer=customer, status="cancelled", cancelled_at=NOON, cancelled_by="customer")
    assert ask(salon, "no_show", missed(add, salon, customer=customer), NOON).status == "accepted"


# --- the other refusals -------------------------------------------------------------------------------

def test_refusals_about_the_recipient_are_stored(salon, add):
    for n, (kw, expected) in enumerate([({"email": None}, "no_email_address"), ({"email_customer": False}, "emails_off_for_booking")]):
        booking = add(salon, START + n * H, **kw)
        first = ask(salon, "reminder", booking, START - 20 * H)
        assert first.reason == expected and first.message_id
        assert ask(salon, "reminder", booking, START - 20 * H) == first
    assert rows(salon, "SELECT 1 FROM outbox_events WHERE event_type = 'message.requested'") == []


def test_a_web_booking_never_uses_the_stored_address(salon, add):
    customer = add_customer(salon.engine, salon.tid, email="stored@example.com")
    assert ask(salon, "reminder", add(salon, START, email=None, customer=customer), START - 20 * H).reason == "no_email_address"


def test_unsubscribed_stops_follow_ups_of_that_business_only(salon, new_salon, add):
    other = new_salon()
    with tenant_session(salon.tid, bind=salon.engine) as s:
        unsubscribe.record(s, unsubscribe.read_token(unsubscribe.make_token(salon.tid, "PRIYA+news@example.com")))
    assert ask(salon, "review_request", completed(add, salon), NOON).reason == "unsubscribed"
    assert ask(salon, "no_show", missed(add, salon), NOON).reason == "unsubscribed"
    assert ask(salon, "reminder", add(salon, START), START - 20 * H).status == "accepted"
    assert ask(other, "review_request", completed(add, other), NOON).status == "accepted"


def test_unsubscribing_between_request_and_send(salon, add, provider):
    ask(salon, "review_request", completed(add, salon), NOON)
    with tenant_session(salon.tid, bind=salon.engine) as s:
        unsubscribe.record(s, unsubscribe.read_token(unsubscribe.make_token(salon.tid, PRIYA)))
    assert deliver(provider, NOON) == ["skipped"] and provider.calls == []


OFF = {
    "reminder": {"reminder_emails": False},
    "review_request": {"review_requests_since": None},
    "no_show": {"no_show_emails_since": None},
    "daily_summary": {"daily_summary_emails": False},
}
MORNING = datetime(2027, 1, 13, 2, 45, tzinfo=UTC)  # 08:15 in Kolkata
TODAY = date(2027, 1, 13)


def ready_to_send(add, salon, kind):
    if kind == "reminder":
        return add(salon, START), START - 20 * H
    if kind == "daily_summary":
        add(salon, START)
        return TODAY, MORNING
    return (completed if kind == "review_request" else missed)(add, salon), NOON


@pytest.mark.parametrize("kind", rules.KINDS)
def test_switched_off_before_the_request(salon, owner_engine, add, kind):
    subject, now = ready_to_send(add, salon, kind)
    set_up(owner_engine, salon, **OFF[kind])
    answer = ask(salon, kind, subject, now)
    assert (answer.reason, answer.message_id) == ("switched_off", None)  # not stored: it may be switched on


@pytest.mark.parametrize("kind", rules.KINDS)
def test_switched_off_between_request_and_send(salon, owner_engine, add, provider, kind):
    subject, now = ready_to_send(add, salon, kind)
    assert ask(salon, kind, subject, now).status == "accepted"
    set_up(owner_engine, salon, **OFF[kind])
    assert deliver(provider, now) == ["skipped"] and provider.calls == []


def test_switched_off_leaves_the_due_lists(salon, owner_engine, add):
    now = datetime.now(UTC)
    set_up(owner_engine, salon, timezone=zone_where_it_is(10))
    add(salon, now + 20 * H)
    add(salon, now - 40 * H, status="completed", marked=now - 30 * H)
    add(salon, now - 44 * H, status="no_show", marked=now - 30 * H)
    for kind in rules.KINDS:
        assert len(due_ids(salon, kind)) == 1, kind
        set_up(owner_engine, salon, **OFF[kind])
        assert due_ids(salon, kind) == [], kind


def test_no_emails_before_an_owner_is_confirmed(new_salon, add):
    salon = new_salon(verified=False)
    assert ask(salon, "reminder", add(salon, START), START - 20 * H).reason == "no_confirmed_owner"
    assert ask(salon, "daily_summary", TODAY, MORNING).reason == "no_confirmed_owner"


def test_the_daily_limit_per_address_is_shared_with_booking_emails(salon, add):
    from app import ratelimit

    for _ in range(limits.CUSTOMER_EMAILS_PER_ADDRESS.max):
        ratelimit.record(limits.CUSTOMER_EMAILS_PER_ADDRESS, limits.mailbox(PRIYA))
    assert ask(salon, "reminder", add(salon, START), START - 20 * H).reason == "daily_limit_reached"


def test_wrong_status(salon, add):
    assert ask(salon, "review_request", missed(add, salon), NOON).reason == "wrong_status"
    assert ask(salon, "no_show", completed(add, salon), NOON).reason == "wrong_status"
    cancelled = add(salon, START, status="cancelled", cancelled_at=NOON, cancelled_by="user")
    assert ask(salon, "reminder", cancelled, START - 20 * H).reason == "wrong_status"


def test_another_business_cannot_use_a_booking_id(salon, new_salon, add):
    booking = add(salon, START)
    for tenant in (new_salon(), type(salon)(**{**vars(salon), "tid": booking})):  # another business; none at all
        with pytest.raises(NotFound):
            ask(tenant, "reminder", booking, START - 20 * H)
    assert rows(salon, "SELECT 1 FROM automated_messages") == []


def test_messages_and_unsubscribes_are_isolated_by_tenant(salon, new_salon, add):
    other = new_salon()
    ask(salon, "reminder", add(salon, START), START - 20 * H)
    with tenant_session(salon.tid, bind=salon.engine) as s:
        unsubscribe.record(s, unsubscribe.read_token(unsubscribe.make_token(salon.tid, PRIYA)))
    for table in ("automated_messages", "email_unsubscribes"):
        assert len(rows(salon, f"SELECT 1 FROM {table}")) == 1
        assert rows(other, f"SELECT 1 FROM {table}") == []
    for sql in (
        "INSERT INTO email_unsubscribes (tenant_id, mailbox_hash) VALUES (:t, repeat('a', 64))",
        "INSERT INTO automated_messages (tenant_id, kind, local_date, status) VALUES (:t, 'daily_summary', '2027-01-01', 'accepted')",
    ):
        with pytest.raises(Exception, match="row-level security"):
            rows(other, sql + " RETURNING 1", t=salon.tid)


# --- once only -------------------------------------------------------------------------------------------

def test_twenty_requests_at_once_give_one_row_one_email_and_one_answer(salon, add, provider):
    booking, now = add(salon, START), START - 20 * H
    answers = at_once([lambda: ask(salon, "reminder", booking, now)] * 20)
    assert len(set(answers)) == 1 and answers[0].status == "accepted"
    assert len(rows(salon, "SELECT 1 FROM automated_messages")) == 1
    deliver(provider, now)
    assert len(provider.inbox) == 1
    assert ask(salon, "reminder", booking, now) == answers[0]  # also after it was sent


def test_twenty_summary_requests_at_once(salon, add, provider):
    add(salon, START)
    answers = at_once([lambda: ask(salon, "daily_summary", TODAY, MORNING)] * 20)
    assert len(set(answers)) == 1 and answers[0].status == "accepted"
    deliver(provider, MORNING)
    assert [m.to for m in provider.inbox] == [salon.owner_email]


def test_nothing_is_lost_if_the_process_dies_after_the_commit(salon, add, provider):
    ask(salon, "reminder", add(salon, START), START - 20 * H)
    assert redis_client().llen(EMAIL_QUEUE) == 0  # the request itself never touches the queue
    assert deliver(provider, START - 20 * H) == ["sent"]


def test_a_crash_after_the_provider_accepted_sends_no_second_email(salon, add, provider):
    ask(salon, "reminder", add(salon, START), START - 20 * H)
    provider.fail_after_accepting = TransientEmailError("timeout")
    assert deliver(provider, START - 20 * H) == ["retry"]
    assert deliver(provider, START - 19 * H) == ["sent"]
    assert len(provider.inbox) == 1 and provider.calls[0] == provider.calls[1]


# --- summary -----------------------------------------------------------------------------------------------

def test_summary_counts_and_content(salon, add, provider):
    add(salon, START)
    add(salon, START + 2 * H, status="completed")
    add(salon, START + 4 * H, status="cancelled", cancelled_at=NOON, cancelled_by="user")
    add(salon, START - D)  # yesterday, not marked
    add(salon, START - 7 * D)  # the oldest day that counts
    add(salon, START - 8 * D)
    add(salon, START + D)
    assert ask(salon, "daily_summary", TODAY, MORNING).status == "accepted"
    add(salon, START + 6 * H)  # after the count: a retry must say the same
    assert deliver(provider, MORNING) == ["sent"]
    [mail] = provider.inbox
    assert mail.to == salon.owner_email
    assert "Bookings today: 2\nNot marked yet: 2\n" in mail.text and "/dashboard\n" in mail.text
    assert "Wednesday, 13 January 2027" in mail.text
    assert not any(x in mail.text + mail.html for x in ("Priya", PRIYA, "Haircut", "+91"))


@pytest.mark.parametrize(
    "hour,minute,expected", [(7, 59, "too_early"), (8, 0, "accepted"), (11, 59, "accepted"), (12, 0, "too_late")]
)
def test_summary_window(salon, add, hour, minute, expected):
    add(salon, START)
    assert reason(ask(salon, "daily_summary", TODAY, at("Asia/Kolkata", 2027, 1, 13, hour, minute))) == expected


def test_summary_for_another_day_or_with_nothing_to_say(salon):
    assert ask(salon, "daily_summary", TODAY - D, MORNING).reason == "wrong_date"
    empty = ask(salon, "daily_summary", TODAY, MORNING)
    assert empty.reason == "nothing_to_report" and empty.message_id


def test_summary_goes_to_every_confirmed_owner_even_with_booking_emails_off(
    salon, owner_engine, make_user, add_member, add, provider
):
    second, unconfirmed = make_user(), make_user()
    add_member(salon.tid, second, "owner")
    add_member(salon.tid, unconfirmed, "owner")
    add_member(salon.tid, make_user(), "manager")
    with owner_engine.begin() as c:
        c.execute(text("UPDATE users SET email_verified_at = now() WHERE id = :u"), {"u": second})
    set_up(owner_engine, salon, owner_booking_emails=False)
    add(salon, START)
    ask(salon, "daily_summary", TODAY, MORNING)
    assert deliver(provider, MORNING) == ["sent", "sent"]
    assert len({m.to for m in provider.inbox}) == 2 and salon.owner_email in {m.to for m in provider.inbox}


def test_due_summaries_in_the_morning_only(salon, owner_engine):
    for hour, expected in ((7, 0), (8, 1), (11, 1), (12, 0)):
        set_up(owner_engine, salon, timezone=zone_where_it_is(hour))
        assert len(due_ids(salon, "daily_summary")) == expected, hour


# --- changing the outcome -------------------------------------------------------------------------------------

def switch(salon, booking, status, now=NOON):
    with tenant_session(salon.tid, bind=salon.engine) as s:
        return bookings.set_status(s, booking, status, now=now, may_switch=True)


def test_the_outcome_can_change_until_the_follow_up_is_sent(salon, add, provider):
    booking = completed(add, salon)
    assert switch(salon, booking, "no_show").status == "no_show"
    changed = switch(salon, booking, "completed")
    assert (changed.status, changed.status_changed_at, changed.follow_up_sent) == ("completed", NOON, False)
    later = NOON + 3 * H
    ask(salon, "review_request", booking, later)
    assert not switch(salon, booking, "no_show", later).follow_up_sent  # accepted, not yet sent
    assert deliver(provider, later) == ["skipped"]
    other = completed(add, salon, start=NOON - 30 * H)
    ask(salon, "review_request", other, NOON)
    deliver(provider, NOON)
    with pytest.raises(FollowUpSent):
        switch(salon, other, "no_show")


def test_a_switch_and_a_send_take_turns(salon, add, provider):
    """Either the email went out and the switch was refused, or the switch won and nothing was sent."""
    for n in range(6):
        booking = completed(add, salon, start=NOON - (26 + n) * H, email=f"race{n}@example.com")
        ask(salon, "review_request", booking, NOON)
        Publisher().run_once()

        def try_switch(b=booking):
            try:
                switch(salon, b, "no_show")
                return True
            except FollowUpSent:
                return False

        switched, _ = at_once([try_switch, lambda: drain(worker(provider, clock=NOON.timestamp))])
        assert len(provider.to(f"race{n}@example.com")) == (0 if switched else 1)
