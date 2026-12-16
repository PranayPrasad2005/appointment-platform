"""Cross-tenant tests: these must fail loudly if isolation ever breaks."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import tenant_session


def add_customer(engine, tid, name, phone=None):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text("INSERT INTO customers (tenant_id, name, phone) VALUES (:t, :n, :p) RETURNING id"),
            {"t": tid, "n": name, "p": phone},
        ).scalar_one()


def names(engine, tid):
    with tenant_session(tid, bind=engine) as s:
        return {r[0] for r in s.execute(text("SELECT name FROM customers"))}


def test_tenant_sees_only_its_own_customers(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    add_customer(app_engine, a, "Alice of A")
    add_customer(app_engine, b, "Bob of B")
    assert names(app_engine, a) == {"Alice of A"}
    assert names(app_engine, b) == {"Bob of B"}


def test_no_tenant_context_sees_nothing(app_engine, make_tenant):
    a = make_tenant()
    add_customer(app_engine, a, "Hidden")
    with app_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM customers")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0


def test_cannot_insert_row_for_another_tenant(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    with pytest.raises(DBAPIError):
        with tenant_session(a, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO customers (tenant_id, name) VALUES (:t, 'Sneaky')"),
                {"t": b},
            )
    assert names(app_engine, b) == set()


def test_cannot_update_or_delete_another_tenants_rows(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    add_customer(app_engine, b, "Victim")
    with tenant_session(a, bind=app_engine) as s:
        assert s.execute(text("UPDATE customers SET name = 'Hacked'")).rowcount == 0
        assert s.execute(text("DELETE FROM customers")).rowcount == 0
    assert names(app_engine, b) == {"Victim"}


def test_tenant_context_does_not_leak_between_transactions(app_engine, make_tenant):
    a = make_tenant()
    add_customer(app_engine, a, "Leak check")
    with app_engine.connect() as c:
        with c.begin():
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(a)})
        # Same pooled connection, new transaction: context must be gone.
        assert c.execute(text("SELECT count(*) FROM customers")).scalar_one() == 0


def test_app_role_cannot_bypass_rls(app_engine):
    with app_engine.connect() as c:
        row = c.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
    assert row == (False, False)


def test_unique_email_is_per_tenant(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    for tid in (a, b):
        with tenant_session(tid, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO users (tenant_id, email, password_hash, role) VALUES (:t, 'Owner@Example.com', 'x', 'owner')"),
                {"t": tid},
            )
    with pytest.raises(DBAPIError):
        with tenant_session(a, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO users (tenant_id, email, password_hash, role) VALUES (:t, 'owner@example.com', 'x', 'staff')"),
                {"t": a},
            )
