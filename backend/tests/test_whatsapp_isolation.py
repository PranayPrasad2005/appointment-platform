"""One business never sees another's WhatsApp, and only the operator gives out numbers."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

import fake_meta
from app.db import scoped_session, tenant_session
from app.whatsapp import numbers
from fake_meta import PHONE, USER_ID
from whatsapp_helpers import fresh_number

TABLES = ("whatsapp_numbers", "whatsapp_contacts", "whatsapp_contact_phones", "conversations", "messages")


@pytest.mark.parametrize("table", TABLES)
def test_rows_are_visible_to_their_own_business_only(world, table):
    a, b = world.business("A"), world.business("B")
    a.receive()
    assert len(a.rows(f"SELECT 1 FROM {table} WHERE tenant_id = :t", t=a.tid)) >= 1
    assert b.rows(f"SELECT 1 FROM {table} WHERE tenant_id = :t", t=a.tid) == []
    with scoped_session() as s:
        assert s.execute(text(f"SELECT 1 FROM {table}")).all() == []


def test_the_same_person_at_two_businesses_is_two_contacts(world):
    a, b = world.business("A"), world.business("B")
    customer = a.customer()
    a.receive("to A")
    b.receive("to B")
    assert a.contacts()[USER_ID].customer_id == customer
    assert b.contacts()[USER_ID].link_state == "none"  # A's customer is not B's business
    a.receive(fake_meta.changed_user_id)
    assert set(b.contacts()) == {USER_ID}
    assert [m.body for m in b.received()] == ["to B"]
    # The same id of Meta's in two businesses: neither blocks the other, or learns of it.
    for line in (a, b):
        line.receive("x", id="wamid.same")
    assert len(a.received()) == 2 and len(b.received()) == 2


@pytest.mark.parametrize("sql", [
    "INSERT INTO whatsapp_contacts (tenant_id, user_id) VALUES (:other, 'IN.1')",
    "INSERT INTO conversations (tenant_id, number_id, contact_id) SELECT :other, number_id, contact_id FROM conversations",
    "INSERT INTO messages (tenant_id, conversation_id, direction, type, status) "
    "SELECT :other, id, 'in', 'text', 'received' FROM conversations",
])
def test_nothing_can_be_written_for_another_business(world, sql):
    a, b = world.business("A"), world.business("B")
    a.receive()
    with pytest.raises(DBAPIError, match="row-level security"):
        a.rows(sql, other=b.tid)


def test_a_conversation_cannot_point_at_another_businesss_contact(world):
    a, b = world.business("A"), world.business("B")
    a.receive()
    contact, number = a.contacts()[USER_ID].id, b.one("SELECT id FROM whatsapp_numbers").id
    with pytest.raises(IntegrityError), tenant_session(b.tid) as s:
        s.execute(text("INSERT INTO conversations (tenant_id, number_id, contact_id) VALUES (:t, :n, :c)"),
                  {"t": b.tid, "n": number, "c": contact})


@pytest.mark.parametrize("sql", [
    "SELECT body FROM whatsapp_events",
    "INSERT INTO whatsapp_events (body_hash, body) VALUES ('x', 'x')",
    "UPDATE whatsapp_numbers SET released_at = now()",
    "INSERT INTO whatsapp_numbers (tenant_id, phone_number_id) VALUES (app_current_tenant(), '123456')",
    "DELETE FROM messages",
    "UPDATE messages SET body = 'changed'",
    "UPDATE messages SET direction = 'in'",
    "DELETE FROM whatsapp_contacts",
])
def test_what_the_app_may_not_do(world, sql):
    line = world.business()
    with pytest.raises(DBAPIError, match="permission denied"):
        line.rows(sql)


def test_the_lookup_gives_ids_only_and_no_released_number(world):
    line = world.business()

    def lookup(number):
        with scoped_session() as s:
            return s.execute(text("SELECT * FROM whatsapp_tenant_for_number(:n)"), {"n": number}).mappings().all()

    (found,) = lookup(line.number)
    assert set(found) == {"tenant_id", "number_id", "assigned_at"} and found["tenant_id"] == line.tid
    assert lookup("%") == [] and lookup(None) == []
    with world.owner_engine.begin() as c:
        c.execute(text("UPDATE whatsapp_numbers SET released_at = now()"))
    assert lookup(line.number) == []


def test_a_number_belongs_to_exactly_one_business(world, make_tenant):
    line = world.business()
    insert = text("INSERT INTO whatsapp_numbers (tenant_id, phone_number_id) VALUES (:t, :p)")
    for tenant, number in ((make_tenant(), line.number), (line.tid, fresh_number()), (None, fresh_number())):
        with pytest.raises(IntegrityError), world.owner_engine.begin() as c:
            c.execute(insert, {"t": tenant, "p": number})


# --- the operator's command ----------------------------------------------------------------------------

def test_assign_list_release(world, make_tenant, capsys):
    a, b, number = make_tenant("a"), make_tenant("b"), fresh_number()
    with world.owner_engine.connect() as c:
        slugs = dict(c.execute(text("SELECT id, slug FROM tenants WHERE id IN (:a, :b)"), {"a": a, "b": b}).all())
    numbers.main(["assign", slugs[a], number])
    assert world.deliver(fake_meta.text_message(number=number)) == "done"
    for slug, other in ((slugs[b], number), (slugs[b], fresh_number()), (slugs[a], number)):
        with pytest.raises(SystemExit, match="already active"):
            numbers.main(["assign", slug, other])
    numbers.main(["release", number])
    with pytest.raises(SystemExit, match="not active"):
        numbers.main(["release", number])
    numbers.main(["assign", slugs[b], number])
    capsys.readouterr()
    numbers.main(["list"])
    first, second = capsys.readouterr().out.splitlines()
    assert slugs[a] in first and "released" in first and slugs[b] in second and "active" in second
    assert PHONE not in first + second
    with tenant_session(b) as s:  # the old conversations stay with the old business
        assert s.execute(text("SELECT count(*) FROM messages")).scalar_one() == 0
    with tenant_session(a) as s:
        assert s.execute(text("SELECT count(*) FROM messages WHERE direction = 'in'")).scalar_one() == 1


def test_mistakes_are_refused(world):
    with pytest.raises(SystemExit, match="no business"):
        numbers.main(["assign", "no-such-business", "106540352242922"])
    for wrong in ("+1 650 555 1234", "abc", "12"):
        with pytest.raises(SystemExit):
            numbers.main(["assign", "x", wrong])


def test_the_command_needs_the_owner(world, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "migrate_database_url", settings.database_url)
    with pytest.raises(DBAPIError):
        numbers.main(["list"])
