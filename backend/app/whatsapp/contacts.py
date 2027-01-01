"""Who is writing? One business's view of a WhatsApp user, and the customer they are.

A person is known by Meta's business-scoped user id, by a phone number, or both. The id
belongs to the business portfolio of the number, and changes when the person's phone
number does. The phone is missing if they use a username.

- The user id decides. A phone under another user id is another person: phone numbers
  are reassigned.
- Two ids are one person only if Meta says so (a system message).
- A customer is linked only through a phone number that Meta supplied, never one that
  somebody typed, and only if that phone was never another person's. Otherwise the
  customer is a suggestion, which staff confirm (link_state "confirm").

Call these inside a tenant's transaction, after lock(): one business's contacts change one
at a time, so two workers cannot create the same person twice.
"""
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from .payloads import IdentityChange


def lock(s: Session, tenant_id: uuid.UUID) -> None:
    s.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('whatsapp-contacts:' || :t, 0))"), {"t": str(tenant_id)})


def _find(s: Session, column: str, value):
    if value is None:
        return None
    return s.execute(text(f"SELECT * FROM whatsapp_contacts WHERE {column} = :v"), {"v": value}).first()


def _create(s: Session, tenant_id: uuid.UUID, user_id: str | None, phone: str | None) -> uuid.UUID:
    return s.execute(
        text("INSERT INTO whatsapp_contacts (tenant_id, user_id, phone) VALUES (:t, :u, :p) RETURNING id"),
        {"t": tenant_id, "u": user_id, "p": phone},
    ).scalar_one()


def resolve(s: Session, tenant_id: uuid.UUID, user_id: str | None, phone: str | None) -> uuid.UUID:
    """The contact who wrote a message, created if new, and linked to a customer if that is safe."""
    found = _find(s, "user_id", user_id)
    if found is not None and found.replaced_by:
        return found.replaced_by  # written before their id changed, delivered after
    if found is not None:
        contact = found.id
    else:
        holder = _find(s, "phone", phone)
        if holder is not None and (holder.user_id is None or user_id is None):
            contact = holder.id
            if user_id is not None:  # until now known by phone only
                s.execute(
                    text("UPDATE whatsapp_contacts SET user_id = :u, updated_at = now() WHERE id = :id"),
                    {"u": user_id, "id": contact},
                )
        else:
            if holder is not None:  # the number has a new owner
                _take_phone_from(s, holder.id)
            contact = _create(s, tenant_id, user_id, phone)
    if phone is not None:
        _set_phone(s, tenant_id, contact, phone)
        _link_customer(s, contact, phone)
    return contact


def _take_phone_from(s: Session, contact: uuid.UUID) -> None:
    s.execute(text("UPDATE whatsapp_contacts SET phone = NULL, updated_at = now() WHERE id = :id"), {"id": contact})


def _set_phone(s: Session, tenant_id: uuid.UUID, contact: uuid.UUID, phone: str) -> None:
    holder = _find(s, "phone", phone)
    if holder is None or holder.id != contact:
        if holder is not None and holder.user_id is None:  # the same person, seen earlier without an id
            _join(s, holder, contact)
        elif holder is not None:
            _take_phone_from(s, holder.id)
        s.execute(
            text("UPDATE whatsapp_contacts SET phone = :p, updated_at = now() WHERE id = :id"), {"p": phone, "id": contact}
        )
    s.execute(
        text(
            "INSERT INTO whatsapp_contact_phones (tenant_id, contact_id, phone) VALUES (:t, :c, :p) "
            "ON CONFLICT (tenant_id, contact_id, phone) DO NOTHING"
        ),
        {"t": tenant_id, "c": contact, "p": phone},
    )


def _link_customer(s: Session, contact: uuid.UUID, phone: str) -> None:
    me = _find(s, "id", contact)
    if me.customer_id:
        return
    customer = s.execute(text("SELECT id FROM customers WHERE phone = :p"), {"p": phone}).scalar_one_or_none()
    somebody_else = s.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM whatsapp_contact_phones WHERE phone = :p AND contact_id <> :me) "
            "OR EXISTS (SELECT 1 FROM whatsapp_contacts WHERE customer_id = :c AND id <> :me)"
        ),
        {"p": phone, "me": contact, "c": customer},
    ).scalar_one()
    linked, suggested = (None, customer) if somebody_else else (customer, None)
    if (me.customer_id, me.suggested_customer_id) != (linked, suggested):
        s.execute(
            text(
                "UPDATE whatsapp_contacts SET customer_id = :l, suggested_customer_id = :s, updated_at = now() WHERE id = :id"
            ),
            {"l": linked, "s": suggested, "id": contact},
        )


def change_identity(s: Session, tenant_id: uuid.UUID, change: IdentityChange) -> bool:
    """Meta says that someone has a new user id. False if we did not know them."""
    old = _find(s, "user_id", change.previous_user_id)
    if old is None:
        # A phone alone is proof only for someone who never had an id.
        old = _find(s, "phone", change.previous_phone)
        if old is None or old.user_id is not None:
            return False
    new = _find(s, "user_id", change.user_id)
    if old.replaced_by or (new is not None and (new.id == old.id or new.replaced_by)):
        return True  # told before
    _join(s, old, new.id if new is not None else _create(s, tenant_id, change.user_id, None))
    return True


def _join(s: Session, old, new: uuid.UUID) -> None:
    """Two contacts are one person: everything known about the old one moves to the new one.

    The old row stays, pointing to the new one, to recognise a message that was on its way.
    Only a conversation that the new one has too stays behind, as history."""
    ids = {"old": old.id, "new": new}
    s.execute(
        text(
            "UPDATE conversations c SET contact_id = :new, updated_at = now() WHERE contact_id = :old AND NOT EXISTS "
            "(SELECT 1 FROM conversations n WHERE n.contact_id = :new AND n.number_id = c.number_id)"
        ),
        ids,
    )
    s.execute(
        text(
            "INSERT INTO whatsapp_contact_phones (tenant_id, contact_id, phone, first_seen_at) "
            "SELECT tenant_id, :new, phone, first_seen_at FROM whatsapp_contact_phones WHERE contact_id = :old "
            "ON CONFLICT (tenant_id, contact_id, phone) DO NOTHING"
        ),
        ids,
    )
    s.execute(text("DELETE FROM whatsapp_contact_phones WHERE contact_id = :old"), ids)
    # The old one first: a customer has one contact, and a phone too.
    s.execute(
        text(
            "UPDATE whatsapp_contacts SET phone = NULL, customer_id = NULL, suggested_customer_id = NULL, "
            "replaced_by = :new, updated_at = now() WHERE id = :old OR replaced_by = :old"
        ),
        ids,
    )
    s.execute(
        text(
            "UPDATE whatsapp_contacts SET customer_id = coalesce(customer_id, :customer), suggested_customer_id = CASE "
            "WHEN coalesce(customer_id, CAST(:customer AS uuid)) IS NULL THEN coalesce(suggested_customer_id, :suggested) END, "
            "updated_at = now() WHERE id = :new"
        ),
        {"new": new, "customer": old.customer_id, "suggested": old.suggested_customer_id},
    )
