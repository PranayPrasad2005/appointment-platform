"""Who wrote, to which business, which customer that is, and what became of our messages."""
import json
import threading
import time
import uuid

import pytest

import fake_meta
from app.whatsapp.intake import Intake
from fake_meta import NEW_USER_ID, PHONE, USER_ID, WORDS, changed_number, changed_user_id, text_message, typed_message

E164 = "+" + PHONE
THIRD = "IN.99999999999999999999"


# --- messages --------------------------------------------------------------------------------

def test_a_message_is_stored_under_the_business_of_its_number(world):
    a, b = world.business("A"), world.business("B")
    assert a.receive(at=time.time() - 60) == "done"
    (m,) = a.received()
    assert (m.type, m.body, m.status) == ("text", WORDS, "received")
    c = a.contacts()[USER_ID]
    assert (c.phone, c.link_state) == (E164, "none")
    conversation = a.one("SELECT * FROM conversations")
    assert conversation.contact_id == c.id
    assert abs((conversation.window_expires_at - m.event_at).total_seconds() - 24 * 3600) < 1
    assert b.received() == [] and b.contacts() == {}


def test_repeated_events_and_messages_change_nothing(world):
    line = world.business()
    event = text_message(number=line.number)
    assert world.deliver(event) == "done"
    assert world.post(event) == 200 and world.intake.run_once() == 0  # the very same body
    other_batch = fake_meta.joined(event, text_message("second", number=line.number, at=time.time() - 5))
    world.deliver(other_batch)  # the same message in another body
    assert sorted(m.body for m in line.received()) == sorted([WORDS, "second"])
    assert len(line.replies()) == 1 and len(line.contacts()) == 1


def test_an_old_message_does_not_shorten_the_window_or_get_an_answer(world):
    line = world.business()
    line.receive("late", at=time.time() - 3 * 86400)  # Meta tries for 7 days
    assert line.replies() == []
    line.receive("now")
    expires = line.one("SELECT window_expires_at FROM conversations")
    line.receive("earlier", at=time.time() - 7200)
    assert line.one("SELECT window_expires_at FROM conversations") == expires
    assert [m.body for m in line.received()] == ["late", "earlier", "now"]


def test_a_clock_ahead_of_ours_does_not_lengthen_the_window(world):
    line = world.business()
    line.receive(at=time.time() + 10 * 86400)
    left = line.one("SELECT extract(epoch FROM window_expires_at - now()) AS s FROM conversations").s
    assert left <= 24 * 3600


def test_our_own_number_is_not_a_customer(world):
    line = world.business()
    assert line.receive(phone=fake_meta.OWN_PHONE) == "ignored"
    assert line.received() == [] and line.replies() == []


@pytest.mark.parametrize("kind,content,words", [
    ("image", {"id": "1", "mime_type": "image/jpeg", "caption": "like this?"}, "like this?"),
    ("button", {"payload": "x", "text": "Book"}, "Book"),
    ("interactive", {"type": "button_reply", "button_reply": {"id": "1", "title": "Yes"}}, "Yes"),
    ("audio", {"id": "1", "voice": True}, None),
    ("location", {"latitude": 1, "longitude": 2}, None),
])
def test_other_kinds_of_message_are_kept_and_answered(world, kind, content, words):
    line = world.business()
    line.receive(typed_message, kind, content)
    (m,) = line.received()
    assert (m.type, m.body) == (kind, words) and len(line.replies()) == 1


@pytest.mark.parametrize("kind,content", [
    ("reaction", {"message_id": "wamid.x", "emoji": "\U0001f44d"}), ("unsupported", {"type": "edit"})])
def test_a_reaction_or_an_edit_gets_no_answer_and_opens_no_window(world, kind, content):
    line = world.business()
    line.receive(typed_message, kind, content)
    assert [m.type for m in line.received()] == [kind] and line.replies() == []
    assert line.one("SELECT window_expires_at FROM conversations").window_expires_at is None


def test_text_that_postgres_cannot_store_is_cleaned(world):
    line = world.business()
    raw = json.dumps(text_message("PLACE", number=line.number)).replace("PLACE", r"a\u0000b\ud83d")
    assert world.deliver(raw.encode()) == "done"
    assert line.received()[0].body == "ab?"


@pytest.mark.parametrize("change", [
    {"id": None}, {"id": 7}, {"id": "has space"}, {"timestamp": None}, {"timestamp": "soon"}, {"timestamp": "9" * 30},
    {"from": None, "from_user_id": None}, {"from": "call me", "from_user_id": ["x"]}, {"type": None}, {"type": ["text"]},
])
def test_a_message_without_what_it_needs_is_ignored(world, change):
    line = world.business()
    event = text_message(number=line.number)
    event["entry"][0]["changes"][0]["value"]["messages"][0].update(change)
    assert world.deliver(event) == "ignored"


def test_two_workers_and_a_burst_of_messages(world):
    line = world.business()
    for n in range(20):
        world.post(text_message(f"m{n}", number=line.number))
    workers = [threading.Thread(target=lambda: [Intake().run_once() for _ in range(3)]) for _ in range(4)]
    [t.start() for t in workers]
    [t.join() for t in workers]
    while world.intake.run_once():
        pass
    assert len(line.received()) == 20
    assert len(line.contacts()) == 1 and len(line.replies()) == 1


# --- numbers that change hands ------------------------------------------------------------------

def test_a_late_message_from_before_the_number_was_ours_is_ignored(world):
    from sqlalchemy import text as sql

    old = world.business("Old")
    with world.owner_engine.begin() as c:
        c.execute(sql("UPDATE whatsapp_numbers SET released_at = now()"))
    new = world.business("New", number=old.number)
    with world.owner_engine.begin() as c:
        c.execute(sql("UPDATE whatsapp_numbers SET assigned_at = now() WHERE released_at IS NULL"))
    for maker in (text_message, changed_user_id):
        assert new.receive(maker, at=time.time() - 60) == "ignored"
    assert new.received() == [] and old.received() == []
    assert new.receive("for you") == "done"  # in the very second it was assigned
    assert [m.body for m in new.received()] == ["for you"] and old.received() == []


# --- who it is --------------------------------------------------------------------------------

def test_phone_missing(world):
    line = world.business()
    line.customer()
    line.receive(phone=None)
    line.receive("again", phone=None)
    c = line.contacts()[USER_ID]
    assert (c.phone, c.link_state) == (None, "none") and len(line.received()) == 2
    line.receive("now with my number")  # Meta shows it again after 30 days or an entry in the contact book
    c = line.contacts()[USER_ID]
    assert (c.phone, c.link_state) == (E164, "linked")
    assert len(line.rows("SELECT 1 FROM conversations")) == 1


def test_user_id_missing_at_first(world):
    line = world.business()
    customer = line.customer()
    line.receive(user_id=None)
    line.receive("second")
    line.receive("third", user_id=None)
    (c,) = line.contacts().values()
    assert (c.user_id, c.phone, c.customer_id) == (USER_ID, E164, customer) and len(line.received()) == 3


def test_known_by_id_and_by_phone_apart_becomes_one(world):
    line = world.business()
    customer = line.customer()
    line.receive("phone only", user_id=None)
    line.receive("id only", phone=None)
    assert len(line.rows("SELECT 1 FROM whatsapp_contacts")) == 2
    line.receive("both")
    c = line.contacts()[USER_ID]
    assert (c.phone, c.customer_id) == (E164, customer)
    assert line.one("SELECT 1 FROM whatsapp_contacts WHERE replaced_by = :c", c=c.id)


def test_a_customer_is_linked_by_metas_phone_and_nothing_else(world):
    line = world.business()
    other = line.customer("+14155550100", "Somebody else")
    line.receive("My number is +14155550100, call me")
    assert line.contacts()[USER_ID].link_state == "none"
    event = text_message("hi", number=line.number)
    contact = event["entry"][0]["changes"][0]["value"]["contacts"][0]
    contact["profile"]["name"], contact["wa_id"] = "+14155550100", "14155550100"  # wa_id is not the phone number
    world.deliver(event)
    c = line.contacts()[USER_ID]
    assert c.customer_id != other and c.link_state == "none"
    mine = line.customer()
    line.receive("hello")
    assert line.contacts()[USER_ID].customer_id == mine
    assert len(line.rows("SELECT 1 FROM customers")) == 2  # none is made


def test_changed_number_keeps_the_person_the_customer_and_the_conversation(world):
    line = world.business()
    customer = line.customer()
    line.receive("before")
    assert line.receive(changed_number) == "done"
    c = line.contacts()[NEW_USER_ID]
    # wa_id "may not match" the phone number, so the new number is not taken from there.
    assert (c.phone, c.customer_id) == (None, customer)
    line.receive("after", user_id=NEW_USER_ID, phone="12195555358")
    c = line.contacts()[NEW_USER_ID]
    assert (c.phone, c.customer_id) == ("+12195555358", customer)
    assert len({m.conversation_id for m in line.received()}) == 1
    old = line.contacts()[USER_ID]
    assert (old.phone, old.customer_id, old.replaced_by) == (None, None, c.id)
    # Written before the change, delivered after it: still the same person.
    line.receive("was on its way")
    assert len({m.conversation_id for m in line.received()}) == 1
    assert line.contacts()[NEW_USER_ID].phone == "+12195555358"


def test_changed_user_id_without_any_phone(world):
    line = world.business()
    line.receive("before", phone=None)
    change = changed_user_id(number=line.number)
    world.deliver(change)
    line.receive(changed_user_id)  # told twice
    line.receive("after", phone=None, user_id=NEW_USER_ID)
    assert len({m.conversation_id for m in line.received()}) == 1
    assert set(line.contacts()) == {USER_ID, NEW_USER_ID}


def test_a_change_from_someone_known_by_phone_only(world):
    line = world.business()
    customer = line.customer()
    line.receive(user_id=None)
    line.receive(changed_number, previous=None)
    c = line.contacts()[NEW_USER_ID]
    assert (c.phone, c.customer_id) == (None, customer)


def test_a_change_we_cannot_place_joins_nobody(world):
    line = world.business()
    assert line.receive(changed_user_id) == "ignored"
    line.receive("hi")
    # The old phone is known, but under another id than the one that changed.
    assert line.receive(changed_number, previous=THIRD) == "ignored"
    assert set(line.contacts()) == {USER_ID}


def test_a_late_system_message_joins_the_two_contacts(world):
    line = world.business()
    customer = line.customer()
    line.receive("before")
    line.receive("after", user_id=NEW_USER_ID)  # same phone, new id, and nobody has told us why
    c = line.contacts()[NEW_USER_ID]
    assert (c.link_state, c.suggested_customer_id) == ("confirm", customer)
    line.receive(changed_user_id)
    c = line.contacts()[NEW_USER_ID]
    assert (c.link_state, c.customer_id, c.suggested_customer_id) == ("linked", customer, None)
    assert line.contacts()[USER_ID].replaced_by == c.id
    assert len({m.conversation_id for m in line.received()}) == 2  # the older one stays as history


def test_a_chain_of_changes(world):
    line = world.business()
    customer = line.customer()
    line.receive("first")
    line.receive(changed_user_id)
    line.receive(changed_user_id, previous=NEW_USER_ID, new=THIRD)
    line.receive("last", user_id=THIRD, phone=None)
    line.receive("very late", user_id=USER_ID)
    assert line.contacts()[THIRD].customer_id == customer
    assert len({m.conversation_id for m in line.received()}) == 1


# --- recycled phone numbers: the new owner is not the old customer -----------------------------------

def assert_marked(line, user_id, customer):
    c = line.contacts()[user_id]
    assert (c.customer_id, c.suggested_customer_id, c.link_state) == (None, customer, "confirm")


def test_a_phone_that_belongs_to_another_user_id(world):
    line = world.business()
    customer = line.customer()
    line.receive("I am Sheena")
    line.receive("I have this number now", user_id=THIRD)
    assert_marked(line, THIRD, customer)
    old = line.contacts()[USER_ID]
    assert (old.customer_id, old.phone) == (customer, None)  # still the customer, no longer that phone
    assert len({m.conversation_id for m in line.received()}) == 2
    line.receive("still me", user_id=THIRD)
    assert_marked(line, THIRD, customer)
    assert len(line.replies()) == 2  # a conversation each, and nothing about the customer in either


def test_a_phone_that_belonged_to_another_user_id_before_they_changed_it(world):
    line = world.business()
    line.receive("I am Sheena")
    line.receive(changed_number)
    assert line.contacts()[NEW_USER_ID].phone is None  # nobody has the old phone now
    customer = line.customer()
    line.receive("new owner", user_id=THIRD)
    assert_marked(line, THIRD, customer)


def test_a_customer_who_is_linked_to_someone_else_already(world):
    line = world.business()
    customer = line.customer()
    line.receive("hi")
    line.rows("UPDATE customers SET phone = '+14155550100' WHERE id = :c RETURNING id", c=customer)
    line.receive("hi", user_id=THIRD, phone="14155550100")
    assert_marked(line, THIRD, customer)
    # Staff correct the customer's phone: there is nothing left to confirm.
    line.rows("UPDATE customers SET phone = :p WHERE id = :c RETURNING id", c=customer, p=E164)
    line.receive("hi", user_id=THIRD, phone="14155550100")
    assert line.contacts()[THIRD].link_state == "none"


# --- statuses ---------------------------------------------------------------------------------------

def replied(world):
    line = world.business()
    line.receive()
    assert world.send() == ["accepted"]
    (reply,) = line.replies()
    return line, reply, reply.provider_message_id


@pytest.mark.parametrize("order,final", [
    (["sent", "delivered", "read"], "read"),
    (["read", "delivered", "sent"], "read"),
    (["delivered", "sent"], "delivered"),
    (["read"], "read"),  # Meta leaves "delivered" out if the chat was open
    (["failed", "sent"], "failed"),
    (["sent", "failed"], "failed"),
    (["failed", "delivered"], "delivered"),  # it did arrive
    (["delivered", "failed"], "delivered"),
])
def test_statuses_never_move_backwards(world, order, final):
    line, reply, pid = replied(world)
    for what in order:
        assert line.status(reply, pid, what) == "done"
        line.status(reply, pid, what, at=time.time() - 1)  # and again
    (reply,) = line.replies()
    assert (reply.status, reply.error) == (final, "131026" if final == "failed" else None)
    if "sent" in order:
        assert (reply.pricing_category, reply.pricing_type) == ("service", "free_customer_service")
    assert len(line.replies()) == 1  # a status is never answered


def test_a_status_is_found_by_metas_id_too(world):
    line, reply, pid = replied(world)
    assert world.deliver(fake_meta.status(None, pid, "delivered", number=line.number)) == "done"
    assert line.replies()[0].status == "delivered"


def test_a_status_about_nothing_of_ours_is_ignored(world):
    line, reply, pid = replied(world)
    for event in (
        fake_meta.status(uuid.uuid4(), fake_meta.new_id(), "read", number=line.number),
        fake_meta.status("not a uuid", fake_meta.new_id(), "read", number=line.number),
        fake_meta.status(reply.id, fake_meta.new_id(), "read", number=line.number),  # our id, another message of Meta's
        fake_meta.status(line.received()[0].id, fake_meta.new_id(), "read", number=line.number),  # not one we sent
    ):
        assert world.deliver(event) == "ignored"
    assert line.replies()[0].status == "accepted" and line.received()[0].status == "received"


def test_another_business_cannot_change_our_status(world):
    line, reply, pid = replied(world)
    other = world.business("Other")
    assert world.deliver(fake_meta.status(reply.id, pid, "read", number=other.number)) == "ignored"
    assert line.replies()[0].status == "accepted"
