"""Customer rows: matched by phone when a booking is made, and managed from the dashboard."""
import base64
import json
import re
import uuid
from dataclasses import dataclass

from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .errors import DuplicatePhone, InvalidInput, NotFound
from .phones import normalize_phone
from .schemas import CustomerOut, CustomerPage


@dataclass(frozen=True)
class CustomerInput:
    name: str
    phone: str
    email: str | None = None


def tenant_region(s: Session) -> str | None:
    """The current tenant's country_code: the default region for phone numbers."""
    return s.execute(text("SELECT country_code FROM tenants")).scalar_one()


def can_email_customers(s: Session) -> bool:
    """May this business email its customers? Only once an owner has confirmed their own address, so
    that nobody can sign up anonymously and send mail through us."""
    return s.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.tenant_id = app_current_tenant() AND m.role = 'owner' AND u.email_verified_at IS NOT NULL)"
        )
    ).scalar_one()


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


# --- dashboard: create, read, update, search ------------------------------------------

CUSTOMER_SELECT = "SELECT id, name, phone, email, whatsapp_opt_in, created_at, updated_at FROM customers"


def _out(row) -> CustomerOut:
    return CustomerOut(**row._mapping)


def get_customer(s: Session, customer_id: uuid.UUID) -> CustomerOut:
    row = s.execute(text(CUSTOMER_SELECT + " WHERE id = :id"), {"id": customer_id}).first()
    if row is None:
        raise NotFound("customer not found")
    return _out(row)


def _existing_with_phone(s: Session, phone: str, other_than: uuid.UUID | None = None) -> uuid.UUID | None:
    return s.execute(
        text("SELECT id FROM customers WHERE phone = :p AND id IS DISTINCT FROM :id"), {"p": phone, "id": other_than}
    ).scalar_one_or_none()


def create_customer(s: Session, tenant_id: uuid.UUID, body):
    """Dashboard create. Unlike the public flow, a duplicate phone is reported (409 with its id):
    staff are allowed to see the business's own customers."""
    phone = normalize_phone(body.phone, tenant_region(s))
    created = s.execute(
        text(
            "INSERT INTO customers (tenant_id, name, phone, email, whatsapp_opt_in) VALUES (:t, :n, :p, :e, :w) "
            "ON CONFLICT (tenant_id, phone) DO NOTHING RETURNING id"
        ),
        {"t": tenant_id, "n": body.name.strip(), "p": phone, "e": body.email, "w": body.whatsapp_opt_in},
    ).scalar_one_or_none()
    if created is None:
        raise DuplicatePhone(_existing_with_phone(s, phone))
    return get_customer(s, created)


def update_customer(s: Session, customer_id: uuid.UUID, changes: dict):
    get_customer(s, customer_id)
    if "phone" in changes:
        changes["phone"] = normalize_phone(changes["phone"], tenant_region(s))
        existing = _existing_with_phone(s, changes["phone"], customer_id)
        if existing is not None:
            raise DuplicatePhone(existing)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    cols = [c for c in changes if c in ("name", "phone", "email", "whatsapp_opt_in")]
    if cols:
        try:
            with s.begin_nested():
                s.execute(
                    text(
                        f"UPDATE customers SET {', '.join(f'{c} = :{c}' for c in cols)}, updated_at = now() "
                        "WHERE id = :id"
                    ),
                    {**changes, "id": customer_id},
                )
        except IntegrityError as exc:  # a concurrent update took the phone
            if isinstance(exc.orig, pg_errors.UniqueViolation):
                raise DuplicatePhone(_existing_with_phone(s, changes["phone"], customer_id)) from None
            raise
    return get_customer(s, customer_id)


def _encode_cursor(name_key: str, customer_id: uuid.UUID) -> str:
    raw = json.dumps([name_key, str(customer_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        name_key, customer_id = json.loads(raw)
        return str(name_key), uuid.UUID(customer_id)
    except (ValueError, TypeError):
        raise InvalidInput("invalid cursor") from None


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_customers(s: Session, q: str | None, cursor: str | None, limit: int) -> CustomerPage:
    """Customers ordered by name, a page at a time (keyset paging: no OFFSET, so page 500 costs what page 1 does).

    q matches: part of the name (case-insensitive; served by the GiST trigram
    index on (tenant_id, lower(name))), digits anywhere in the phone, or the
    exact email.
    """
    where = ["tenant_id = app_current_tenant()"]  # also enforced by RLS; stated so the planner uses the index
    params: dict = {"limit": limit + 1}
    if q and q.strip():
        q = q.strip()
        alternatives = ["lower(name) LIKE :name_pat"]
        params["name_pat"] = f"%{_like_escape(q.lower())}%"
        digits = re.sub(r"\D", "", q)
        if len(digits) >= 3:
            alternatives.append("phone LIKE :phone_pat")
            params["phone_pat"] = f"%{digits}%"
        if "@" in q:
            alternatives.append("lower(email) = lower(:email)")
            params["email"] = q
        where.append("(" + " OR ".join(alternatives) + ")")
    if cursor:
        name_key, after_id = _decode_cursor(cursor)
        where.append("(lower(name), id) > (:after_name, :after_id)")
        params.update(after_name=name_key, after_id=after_id)
    rows = s.execute(
        text(
            "SELECT id, name, phone, email, whatsapp_opt_in, created_at, updated_at, lower(name) AS name_key "
            f"FROM customers WHERE {' AND '.join(where)} ORDER BY lower(name), id LIMIT :limit"
        ),
        params,
    ).all()
    page, more = rows[:limit], len(rows) > limit
    items = [_out(r) for r in page]
    return CustomerPage(items=items, next_cursor=_encode_cursor(page[-1].name_key, page[-1].id) if more else None)
