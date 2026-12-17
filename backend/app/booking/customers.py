"""Customer rows: found by phone when a booking is made (dashboard CRUD comes with the routes)."""
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from .phones import normalize_phone


@dataclass(frozen=True)
class CustomerInput:
    name: str
    phone: str
    email: str | None = None


def tenant_region(s: Session) -> str | None:
    """The current tenant's country_code: the default region for phone numbers."""
    return s.execute(text("SELECT country_code FROM tenants")).scalar_one()


def find_or_create(s: Session, tenant_id: uuid.UUID, customer: CustomerInput) -> uuid.UUID:
    """The customer with this phone, created if new. An existing customer is never modified.

    A booking form cannot prove who owns a phone number, so whatever name or
    email it carries must not overwrite what the business already has on file
    (the name typed is kept on the booking as contact_name instead).
    ON CONFLICT DO NOTHING waits for a concurrent insert of the same phone, so
    two first-time bookings from one number still give one customer.
    """
    phone = normalize_phone(customer.phone, tenant_region(s))
    created = s.execute(
        text(
            "INSERT INTO customers (tenant_id, name, phone, email) VALUES (:t, :n, :p, :e) "
            "ON CONFLICT (tenant_id, phone) DO NOTHING RETURNING id"
        ),
        {"t": tenant_id, "n": customer.name.strip(), "p": phone, "e": customer.email},
    ).scalar_one_or_none()
    if created is not None:
        return created
    return s.execute(text("SELECT id FROM customers WHERE phone = :p"), {"p": phone}).scalar_one()
