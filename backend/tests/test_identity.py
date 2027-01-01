"""Global users, memberships, and the pre-login SECURITY DEFINER functions."""
import secrets
import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import scoped_session, tenant_session, user_session

AUTH_FUNCTIONS = {
    "auth_find_user",
    "auth_user_tenants",
    "auth_consume_token",
    "auth_rotate_refresh",
    "auth_revoke_refresh",
    "auth_find_invitation",
    "auth_consume_invitation",
}


def new_hash():
    return secrets.token_hex(32)


def add_auth_token(engine, user_id, purpose, minutes=30):
    h = new_hash()
    with user_session(user_id, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) "
                "VALUES (:u, :p, :h, now() + make_interval(mins => :m))"
            ),
            {"u": user_id, "p": purpose, "h": h, "m": minutes},
        )
    return h


def add_refresh_token(engine, tenant_id, user_id, minutes=60):
    h = new_hash()
    with tenant_session(tenant_id, user_id=user_id, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, expires_at) "
                "VALUES (:u, :t, :h, now() + make_interval(mins => :m))"
            ),
            {"u": user_id, "t": tenant_id, "h": h, "m": minutes},
        )
    return h


def consume(engine, token_hash, purpose):
    with scoped_session(bind=engine) as s:
        return s.execute(
            text("SELECT user_id FROM auth_consume_token(:h, :p)"), {"h": token_hash, "p": purpose}
        ).scalar_one_or_none()


def rotate(engine, token_hash, new):
    with scoped_session(bind=engine) as s:
        return s.execute(
            text("SELECT * FROM auth_rotate_refresh(:h, :n, now() + interval '1 day')"), {"h": token_hash, "n": new}
        ).all()


def age_rotation(owner_engine, token_hash, seconds=11):
    """Pretend the token was rotated `seconds` ago (outside the 10-second grace window)."""
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE refresh_tokens SET rotated_at = rotated_at - make_interval(secs => :s) WHERE token_hash = :h"),
            {"s": seconds, "h": token_hash},
        )


def revoked(owner_engine, token_hash):
    with owner_engine.connect() as c:
        return c.execute(
            text("SELECT revoked_at IS NOT NULL FROM refresh_tokens WHERE token_hash = :h"), {"h": token_hash}
        ).scalar_one_or_none()


# --- roles and function security -------------------------------------------

def test_auth_lookup_role_cannot_log_in_or_bypass_rls(owner_engine):
    with owner_engine.connect() as c:
        row = c.execute(
            text("SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = 'auth_lookup'")
        ).one()
    assert row == (False, False, False)


def test_app_user_is_not_a_member_of_auth_lookup(owner_engine, app_engine):
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT pg_has_role('app_user', 'auth_lookup', 'MEMBER')")).scalar_one() is False
    with pytest.raises(DBAPIError), app_engine.connect() as c:
        c.execute(text("SET ROLE auth_lookup"))


def test_auth_functions_are_definer_owned_by_auth_lookup_and_only_app_user_may_call(owner_engine):
    with owner_engine.connect() as c:
        rows = c.execute(
            text(
                """
                SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig,
                       array(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END
                             FROM aclexplode(p.proacl) a
                             WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> p.proowner)
                FROM pg_proc p WHERE p.proname LIKE 'auth\\_%'
                """
            )
        ).all()
    assert {r[0] for r in rows} == AUTH_FUNCTIONS
    for name, owner, definer, config, callers in rows:
        assert owner == "auth_lookup", name
        assert definer is True, name
        assert config == ["search_path=public, pg_temp"], name
        assert callers == ["app_user"], name


# --- public_lookup (migration 0011) ---------------------------------------------

PUBLIC_FUNCTIONS = {"public_tenant_by_slug"}


def test_public_lookup_role_cannot_log_in_or_bypass_rls_and_app_user_is_not_a_member(owner_engine, app_engine):
    with owner_engine.connect() as c:
        row = c.execute(
            text("SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = 'public_lookup'")
        ).one()
        assert row == (False, False, False)
        assert c.execute(text("SELECT pg_has_role('app_user', 'public_lookup', 'MEMBER')")).scalar_one() is False
    with pytest.raises(DBAPIError), app_engine.connect() as c:
        c.execute(text("SET ROLE public_lookup"))


def test_public_functions_are_definer_owned_by_public_lookup_and_only_app_user_may_call(owner_engine):
    with owner_engine.connect() as c:
        rows = c.execute(
            text(
                """
                SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig,
                       array(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END
                             FROM aclexplode(p.proacl) a
                             WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> p.proowner)
                FROM pg_proc p WHERE p.proname LIKE 'public\\_%'
                """
            )
        ).all()
    assert {r[0] for r in rows} == PUBLIC_FUNCTIONS
    for name, owner, definer, config, callers in rows:
        assert owner == "public_lookup", name
        assert definer is True, name
        assert config == ["search_path=public, pg_temp"], name
        assert callers == ["app_user"], name


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT whatsapp_phone_id FROM tenants",  # tenants columns beyond the five it needs
        "SELECT password_hash FROM users",
        "SELECT id FROM customers",
        "SELECT id FROM bookings",
    ],
)
def test_public_lookup_reads_only_five_tenant_columns(owner_engine, sql):
    with pytest.raises(DBAPIError), owner_engine.connect() as c:
        c.execute(text("SET ROLE public_lookup"))
        c.execute(text(sql))


def test_public_tenant_by_slug_returns_only_enabled_tenants_and_minimal_columns(owner_engine, app_engine, make_tenant):
    on, off = make_tenant("on"), make_tenant("off")
    with owner_engine.begin() as c:
        c.execute(text("UPDATE tenants SET public_booking_enabled = false WHERE id = :id"), {"id": off})
        slugs = dict(c.execute(text("SELECT id, slug FROM tenants WHERE id IN (:a, :b)"), {"a": on, "b": off}).all())

    def lookup(slug):
        with scoped_session(bind=app_engine) as s:  # no tenant set: plain RLS would show nothing
            return s.execute(text("SELECT * FROM public_tenant_by_slug(:s)"), {"s": slug}).mappings().all()

    found = lookup(slugs[on])
    assert len(found) == 1 and set(found[0]) == {"id", "name", "timezone"} and found[0]["id"] == on
    assert lookup(slugs[off]) == []
    assert lookup("no-such-slug") == []
    assert lookup("%") == []  # compared with =, not LIKE


# --- outbox_relay and maintenance (migration 0014) --------------------------------

NARROW_ROLES = {
    "outbox_relay": ("outbox", {"outbox_claim", "outbox_mark_delivered", "outbox_mark_failed"}),
    "maintenance": (
        "cleanup",
        {
            "cleanup_idempotency_keys",
            "cleanup_booking_links",
            "cleanup_invitations",
            "cleanup_notification_log",
            "cleanup_outbox_events",
            "cleanup_whatsapp_events",  # migration 0017
        },
    ),
    "automation": (  # migrations 0015 and 0016
        "automation",
        {
            "automation_due_reminders",
            "automation_due_review_requests",
            "automation_due_no_shows",
            "automation_due_summaries",
            "automation_check_credential",
            "automation_record_poll",  # migration 0016
            "automation_raise_alarms",
            "automation_pending_alarms",
            "automation_alarm_queued",
        },
    ),
    "whatsapp_intake": (  # migration 0017
        "whatsapp",
        {"whatsapp_store_event", "whatsapp_claim_events", "whatsapp_finish_event", "whatsapp_tenant_for_number"},
    ),
}


@pytest.mark.parametrize("role", NARROW_ROLES)
def test_publisher_and_cleanup_roles_cannot_log_in_or_bypass_rls_or_be_assumed(owner_engine, app_engine, role):
    with owner_engine.connect() as c:
        row = c.execute(
            text("SELECT rolcanlogin, rolbypassrls, rolsuper, pg_has_role('app_user', oid, 'MEMBER') "
                 "FROM pg_roles WHERE rolname = :r"), {"r": role},
        ).one()
    assert row == (False, False, False, False)
    with pytest.raises(DBAPIError), app_engine.connect() as c:
        c.execute(text(f"SET ROLE {role}"))


@pytest.mark.parametrize("role", NARROW_ROLES)
def test_publisher_and_cleanup_functions_follow_the_definer_rules(owner_engine, role):
    prefix, expected = NARROW_ROLES[role]
    with owner_engine.connect() as c:
        rows = c.execute(
            text(
                """
                SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig,
                       array(SELECT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END
                             FROM aclexplode(p.proacl) a
                             WHERE a.privilege_type = 'EXECUTE' AND a.grantee <> p.proowner)
                FROM pg_proc p WHERE p.proname LIKE :prefix
                """
            ),
            {"prefix": prefix + "\\_%"},
        ).all()
    assert {r[0] for r in rows} == expected
    for name, owner, definer, config, callers in rows:
        assert (owner, definer, config, callers) == (role, True, ["search_path=public, pg_temp"], ["app_user"]), name


@pytest.mark.parametrize(
    "role,sql",
    [
        ("outbox_relay", "SELECT payload FROM outbox_events"),
        ("outbox_relay", "DELETE FROM outbox_events"),
        ("outbox_relay", "SELECT id FROM bookings"),
        ("outbox_relay", "SELECT id FROM users"),
        ("maintenance", "SELECT recipient FROM notification_log"),
        ("maintenance", "SELECT email FROM invitations"),
        ("maintenance", "SELECT token_hash FROM booking_links"),
        ("maintenance", "DELETE FROM bookings"),
        ("maintenance", "DELETE FROM customers"),
        ("maintenance", "UPDATE outbox_deliveries SET status = 'pending'"),
        ("automation", "SELECT name FROM tenants"),
        ("automation", "SELECT review_link FROM tenants"),
        ("automation", "SELECT contact_email FROM bookings"),
        ("automation", "SELECT contact_name FROM bookings"),
        ("automation", "SELECT customer_id FROM bookings"),
        ("automation", "SELECT id FROM customers"),
        ("automation", "SELECT id FROM users"),
        ("automation", "SELECT mailbox_hash FROM email_unsubscribes"),
        ("automation", "INSERT INTO automated_messages DEFAULT VALUES"),
        ("automation", "UPDATE bookings SET status = 'completed'"),
        ("automation", "UPDATE service_credentials SET revoked_at = NULL"),
        ("maintenance", "SELECT body FROM whatsapp_events"),
        ("whatsapp_intake", "SELECT id FROM whatsapp_contacts"),
        ("whatsapp_intake", "SELECT id FROM conversations"),
        ("whatsapp_intake", "SELECT id FROM messages"),
        ("whatsapp_intake", "SELECT name FROM tenants"),
        ("whatsapp_intake", "SELECT id FROM customers"),
        ("whatsapp_intake", "UPDATE whatsapp_numbers SET released_at = now()"),
        ("whatsapp_intake", "DELETE FROM whatsapp_events"),
    ],
)
def test_publisher_and_cleanup_roles_reach_nothing_else(owner_engine, role, sql):
    with pytest.raises(DBAPIError, match="permission denied"), owner_engine.connect() as c:
        c.execute(text(f"SET ROLE {role}"))
        c.execute(text(sql))


# --- users and memberships --------------------------------------------------

def test_email_is_unique_across_all_tenants_ignoring_case(make_user):
    make_user(email="Owner@Example.com")
    with pytest.raises(DBAPIError):
        make_user(email="owner@example.com")


def test_users_not_visible_across_tenants(app_engine, make_tenant, make_user, add_member):
    a, b = make_tenant(), make_tenant()
    ua, ub = make_user(), make_user()
    add_member(a, ua)
    add_member(b, ub)

    def visible(**ctx):
        with scoped_session(bind=app_engine, **ctx) as s:
            return set(s.execute(text("SELECT id FROM users")).scalars())

    assert visible(tenant_id=a) == {ua}
    assert visible(tenant_id=b) == {ub}
    assert visible() == set()
    assert visible(user_id=ub) == {ub}  # yourself, with no tenant
    assert visible(tenant_id=a, user_id=ub) == {ua, ub}  # yourself plus tenant a's members


def test_one_user_can_belong_to_two_tenants(app_engine, make_tenant, make_user, add_member):
    a, b = make_tenant(), make_tenant()
    u = make_user()
    add_member(a, u, "owner")
    add_member(b, u, "staff")
    for tid in (a, b):
        with tenant_session(tid, bind=app_engine) as s:
            assert s.execute(text("SELECT id FROM users")).scalars().all() == [u]


def test_app_user_cannot_read_password_hash(app_engine, make_user):
    u = make_user()
    with pytest.raises(DBAPIError), user_session(u, bind=app_engine) as s:
        s.execute(text("SELECT password_hash FROM users"))


def test_user_can_only_create_and_change_own_row(app_engine, make_tenant, make_user, add_member):
    a = make_tenant()
    me, colleague = make_user(), make_user()
    add_member(a, me)
    add_member(a, colleague)
    with tenant_session(a, user_id=me, bind=app_engine) as s:
        result = s.execute(text("UPDATE users SET email = 'taken@example.com' WHERE id = :id"), {"id": colleague})
        assert result.rowcount == 0
    with pytest.raises(DBAPIError), user_session(me, bind=app_engine) as s:
        s.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (gen_random_uuid(), 'x@example.com', 'h')")
        )


# --- pre-login lookups ------------------------------------------------------

def test_auth_find_user_returns_only_id_and_hash(app_engine, make_user):
    u = make_user(email="Find.Me@example.com", password_hash="stored-hash")
    with scoped_session(bind=app_engine) as s:
        result = s.execute(text("SELECT * FROM auth_find_user('find.me@EXAMPLE.com')"))
        assert list(result.keys()) == ["id", "password_hash"]
        assert result.all() == [(u, "stored-hash")]
        assert s.execute(text("SELECT * FROM auth_find_user('nobody@example.com')")).all() == []


def test_auth_user_tenants_reads_user_from_context(app_engine, make_tenant, make_user, add_member):
    a, b, other = make_tenant(), make_tenant(), make_tenant()
    u = make_user()
    add_member(a, u, "owner")
    add_member(b, u, "staff")
    add_member(other, make_user(), "owner")
    with user_session(u, bind=app_engine) as s:
        rows = s.execute(text("SELECT tenant_id, role FROM auth_user_tenants()")).all()
    assert set(rows) == {(a, "owner"), (b, "staff")}
    with scoped_session(bind=app_engine) as s:
        assert s.execute(text("SELECT * FROM auth_user_tenants()")).all() == []


def add_invitation(engine, tenant_id, email, role="staff", minutes=60):
    h = new_hash()
    with tenant_session(tenant_id, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO invitations (tenant_id, email, role, token_hash, expires_at) "
                "VALUES (:t, :e, :r, :h, now() + make_interval(mins => :m))"
            ),
            {"t": tenant_id, "e": email, "r": role, "h": h, "m": minutes},
        )
    return h


def test_auth_find_invitation_returns_minimal_columns_and_changes_nothing(app_engine, make_tenant, make_user):
    make_user(email="Has.Account@example.com")
    known = add_invitation(app_engine, make_tenant(), "has.account@EXAMPLE.com")
    unknown = add_invitation(app_engine, make_tenant(), "nobody-yet@example.com", role="manager")
    expired = add_invitation(app_engine, make_tenant(), "late@example.com", minutes=-1)

    def find(h):
        with scoped_session(bind=app_engine) as s:
            return s.execute(text("SELECT * FROM auth_find_invitation(:h)"), {"h": h}).mappings().all()

    for _ in range(2):
        assert find(known) == [
            {"tenant_name": "Test business", "email": "has.account@EXAMPLE.com", "role": "staff", "has_account": True}
        ]
    assert find(unknown)[0]["has_account"] is False
    assert find(expired) == [] and find(new_hash()) == []


def test_auth_consume_invitation_works_once_and_not_after_expiry(app_engine, make_tenant):
    tid = make_tenant()
    good, late = add_invitation(app_engine, tid, "a@example.com"), add_invitation(app_engine, tid, "b@example.com", minutes=-1)

    def consume_invitation(h):
        with scoped_session(bind=app_engine) as s:
            return s.execute(text("SELECT * FROM auth_consume_invitation(:h)"), {"h": h}).mappings().all()

    (row,) = consume_invitation(good)
    assert set(row) == {"id", "tenant_id", "email", "role", "staff_member_id"} and row["tenant_id"] == tid
    assert consume_invitation(good) == [] and consume_invitation(late) == []


def test_invitations_are_isolated_by_tenant_and_never_for_an_owner(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    add_invitation(app_engine, a, "a@example.com")
    with scoped_session(bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM invitations")).scalar_one() == 0
    with tenant_session(b, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM invitations")).scalar_one() == 0
        assert s.execute(text("UPDATE invitations SET status = 'revoked'")).rowcount == 0
    for sql in (
        # another tenant's row; an owner invitation; reading the hash; changing the role later
        "INSERT INTO invitations (tenant_id, email, role, token_hash, expires_at) VALUES (:a, 'x@example.com', 'staff', 'h1', now())",
        "INSERT INTO invitations (tenant_id, email, role, token_hash, expires_at) VALUES (:b, 'x@example.com', 'owner', 'h2', now())",
        "SELECT token_hash FROM invitations WHERE tenant_id IN (:a, :b)",
        "UPDATE invitations SET role = 'manager' WHERE tenant_id IN (:a, :b)",
    ):
        with pytest.raises(DBAPIError), tenant_session(b, bind=app_engine) as s:
            s.execute(text(sql), {k: v for k, v in {"a": a, "b": b}.items() if f":{k}" in sql})


# --- reset and verification tokens -----------------------------------------

def test_token_is_consumed_once(app_engine, make_user):
    u = make_user()
    h = add_auth_token(app_engine, u, "reset")
    assert consume(app_engine, h, "reset") == u
    assert consume(app_engine, h, "reset") is None


def test_expired_token_is_rejected(app_engine, make_user):
    h = add_auth_token(app_engine, make_user(), "reset", minutes=-1)
    assert consume(app_engine, h, "reset") is None


def test_token_only_works_for_its_purpose(app_engine, make_user):
    u = make_user()
    h = add_auth_token(app_engine, u, "verify")
    assert consume(app_engine, h, "reset") is None
    assert consume(app_engine, h, "verify") == u


def test_app_user_cannot_read_tokens_directly(app_engine, make_user):
    u = make_user()
    add_auth_token(app_engine, u, "reset")
    with pytest.raises(DBAPIError), user_session(u, bind=app_engine) as s:
        s.execute(text("SELECT token_hash FROM auth_tokens"))


def test_reset_token_single_use_under_concurrent_requests(app_engine, owner_engine, make_user):
    u = make_user()
    h = add_auth_token(app_engine, u, "reset")
    second_result = {}

    def second_request():
        second_result["user"] = consume(app_engine, h, "reset")

    with app_engine.connect() as first:
        tx = first.begin()
        # First request consumes the token but has not committed: it holds the row lock.
        assert first.execute(text("SELECT user_id FROM auth_consume_token(:h, 'reset')"), {"h": h}).scalar_one() == u
        worker = threading.Thread(target=second_request)
        worker.start()
        # Wait until the second request is really blocked on that lock.
        deadline = time.monotonic() + 5
        with owner_engine.connect() as watch:
            while True:
                waiting = watch.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND query LIKE '%auth_consume_token%'"
                    )
                ).scalar_one()
                # pg_stat_activity is snapshotted once per transaction: end it to see fresh state.
                watch.rollback()
                if waiting:
                    break
                assert time.monotonic() < deadline, "second request never blocked"
                time.sleep(0.05)
        tx.commit()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert second_result["user"] is None


# --- refresh token rotation -------------------------------------------------

def test_rotate_refresh_replaces_token(app_engine, owner_engine, make_tenant, make_user, add_member):
    t, u = make_tenant(), make_user()
    add_member(t, u)
    old, new = add_refresh_token(app_engine, t, u), new_hash()
    assert rotate(app_engine, old, new) == [(u, t, "rotated")]
    assert revoked(owner_engine, old) is True
    assert revoked(owner_engine, new) is False


def test_reused_refresh_token_revokes_all_of_that_users_tokens(
    app_engine, owner_engine, make_tenant, make_user, add_member
):
    t, u, bystander = make_tenant(), make_user(), make_user()
    add_member(t, u)
    add_member(t, bystander)
    old, new = add_refresh_token(app_engine, t, u), new_hash()
    other_session = add_refresh_token(app_engine, t, u)
    bystander_token = add_refresh_token(app_engine, t, bystander)
    rotate(app_engine, old, new)
    age_rotation(owner_engine, old)  # outside the grace window

    replay = new_hash()
    assert rotate(app_engine, old, replay) == []
    assert revoked(owner_engine, new) is True
    assert revoked(owner_engine, other_session) is True
    assert revoked(owner_engine, replay) is None  # never inserted
    assert revoked(owner_engine, bystander_token) is False


def test_expired_refresh_token_is_not_rotated_and_revokes_nothing(
    app_engine, owner_engine, make_tenant, make_user, add_member
):
    t, u = make_tenant(), make_user()
    add_member(t, u)
    expired = add_refresh_token(app_engine, t, u, minutes=-1)
    live = add_refresh_token(app_engine, t, u)
    assert rotate(app_engine, expired, new_hash()) == []
    assert revoked(owner_engine, live) is False


def test_refresh_tokens_visible_only_to_their_user(app_engine, make_tenant, make_user, add_member):
    t, u, colleague = make_tenant(), make_user(), make_user()
    add_member(t, u)
    add_member(t, colleague)
    add_refresh_token(app_engine, t, u)
    with tenant_session(t, user_id=colleague, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM refresh_tokens")).scalar_one() == 0
    with tenant_session(t, user_id=u, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM refresh_tokens")).scalar_one() == 1


def test_reuse_within_grace_window_is_in_progress_and_revokes_nothing(
    app_engine, owner_engine, make_tenant, make_user, add_member
):
    t, u = make_tenant(), make_user()
    add_member(t, u)
    old, new = add_refresh_token(app_engine, t, u), new_hash()
    other_session = add_refresh_token(app_engine, t, u)
    rotate(app_engine, old, new)

    second = new_hash()
    assert rotate(app_engine, old, second) == [(None, None, "in_progress")]
    assert revoked(owner_engine, new) is False
    assert revoked(owner_engine, other_session) is False
    assert revoked(owner_engine, second) is None  # never inserted


def test_concurrent_rotation_gives_one_rotation_and_one_in_progress(
    app_engine, owner_engine, make_tenant, make_user, add_member
):
    """Two requests with the same token at the same moment: the second waits
    for the first's row lock, then sees the fresh rotation."""
    t, u = make_tenant(), make_user()
    add_member(t, u)
    old, first_new, second_new = add_refresh_token(app_engine, t, u), new_hash(), new_hash()
    second_result = {}

    def second_request():
        second_result["rows"] = rotate(app_engine, old, second_new)

    with app_engine.connect() as first:
        tx = first.begin()
        rows = first.execute(
            text("SELECT * FROM auth_rotate_refresh(:h, :n, now() + interval '1 day')"), {"h": old, "n": first_new}
        ).all()
        assert rows == [(u, t, "rotated")]
        worker = threading.Thread(target=second_request)
        worker.start()
        deadline = time.monotonic() + 5
        with owner_engine.connect() as watch:
            while True:
                waiting = watch.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND query LIKE '%auth_rotate_refresh%'"
                    )
                ).scalar_one()
                watch.rollback()
                if waiting:
                    break
                assert time.monotonic() < deadline, "second request never blocked"
                time.sleep(0.05)
        tx.commit()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert second_result["rows"] == [(None, None, "in_progress")]
    assert revoked(owner_engine, first_new) is False


def test_reusing_a_logged_out_token_counts_as_replay(app_engine, owner_engine, make_tenant, make_user, add_member):
    """Revoked by logout, not by rotation: no grace window applies."""
    t, u = make_tenant(), make_user()
    add_member(t, u)
    logged_out, other_session = add_refresh_token(app_engine, t, u), add_refresh_token(app_engine, t, u)
    with scoped_session(bind=app_engine) as s:
        s.execute(text("SELECT auth_revoke_refresh(:h)"), {"h": logged_out})
    assert rotate(app_engine, logged_out, new_hash()) == []
    assert revoked(owner_engine, other_session) is True


def test_revoke_refresh_revokes_only_that_token_and_is_idempotent(
    app_engine, owner_engine, make_tenant, make_user, add_member
):
    t, u = make_tenant(), make_user()
    add_member(t, u)
    target, other = add_refresh_token(app_engine, t, u), add_refresh_token(app_engine, t, u)
    with scoped_session(bind=app_engine) as s:
        assert s.execute(text("SELECT auth_revoke_refresh(:h)"), {"h": target}).scalar_one() is None
        s.execute(text("SELECT auth_revoke_refresh(:h)"), {"h": target})  # again: no error
        s.execute(text("SELECT auth_revoke_refresh(:h)"), {"h": new_hash()})  # unknown: no error
    assert revoked(owner_engine, target) is True
    assert revoked(owner_engine, other) is False
    with owner_engine.connect() as c:
        rotated = c.execute(
            text("SELECT rotated_at FROM refresh_tokens WHERE token_hash = :h"), {"h": target}
        ).scalar_one()
    assert rotated is None  # logout is not a rotation
