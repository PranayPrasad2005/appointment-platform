"""Visits that are due, for the check. Prints {kind: [address, ...]} of who should get an email.

Runs in the backend's image, on the throwaway database, as its owner.
"""
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text

from app.config import settings

REMINDERS = 105  # more than one page of 100
FOLLOW_UPS = 4
SUMMARIES = 4

if settings.environment != "test":
    sys.exit("only for the check")

engine = create_engine(settings.migrate_database_url)
now = datetime.now(UTC)
shift = (10 - now.hour + 12) % 24 - 12  # 10 in the morning there: no quiet hours, and summaries are due
zone = "Etc/GMT" if shift == 0 else f"Etc/GMT{-shift:+d}"
expected: dict[str, list[str]] = {kind: [] for kind in ("reminder", "review_request", "no_show", "daily_summary")}


def business(c, name, **switches):
    values = {"id": uuid.uuid4(), "slug": f"check-{name}", "name": f"Check {name}", "timezone": zone, **switches}
    c.execute(text(f"INSERT INTO tenants ({', '.join(values)}) VALUES ({', '.join(':' + k for k in values)})"), values)
    owner = f"owner-{name}@check.example"
    user = uuid.uuid4()
    c.execute(
        text("INSERT INTO users (id, email, password_hash, email_verified_at) VALUES (:u, :e, 'x', now())"), {"u": user, "e": owner}
    )
    c.execute(text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"), {"t": values["id"], "u": user})
    return values["id"], owner


with engine.begin() as c:
    long_ago = now - timedelta(days=60)
    salon, _ = business(
        c, "salon", daily_summary_emails=False, review_link="https://example.com/review",
        review_requests_since=long_ago, no_show_emails_since=long_ago,
    )
    service = c.execute(
        text("INSERT INTO services (tenant_id, name, duration_minutes, buffer_minutes, price_minor, currency) "
             "VALUES (:t, 'Haircut', 5, 0, 50000, 'INR') RETURNING id"), {"t": salon},
    ).scalar_one()
    staff = c.execute(text("INSERT INTO staff_members (tenant_id, name) VALUES (:t, 'Asha') RETURNING id"), {"t": salon}).scalar_one()
    c.execute(text("INSERT INTO staff_services (tenant_id, staff_id, service_id) VALUES (:t, :st, :sv)"),
              {"t": salon, "st": staff, "sv": service})
    number = 0

    def visit(kind, status, start, marked=None, email=True):
        global number
        number += 1
        address = f"{kind}-{number}@check.example" if email else None
        customer = c.execute(
            text("INSERT INTO customers (tenant_id, name, phone, email) VALUES (:t, 'Customer', :p, :e) RETURNING id"),
            {"t": salon, "p": f"+91981230{number:04d}", "e": address},
        ).scalar_one()
        c.execute(
            text(
                "INSERT INTO bookings (tenant_id, service_id, staff_id, customer_id, start_at, end_at, blocks_until, source, "
                "price_minor, currency, status, status_changed_at, created_at, contact_email) VALUES (:t, :sv, :st, :c, :start, "
                ":end, :end, 'web', 50000, 'INR', :status, :marked, :start - interval '10 days', :e)"
            ),
            {"t": salon, "sv": service, "st": staff, "c": customer, "start": start, "end": start + timedelta(minutes=5),
             "status": status, "marked": marked, "e": address},
        )
        if email:
            expected[kind].append(address)

    for i in range(REMINDERS):
        visit("reminder", "confirmed", now + timedelta(hours=8, minutes=5 * i), email=i > 0)  # one without an address: refused
    for i in range(FOLLOW_UPS):
        visit("review_request", "completed", now - timedelta(hours=20, minutes=5 * i), marked=now - timedelta(hours=18))
        visit("no_show", "no_show", now - timedelta(hours=40, minutes=5 * i), marked=now - timedelta(hours=26))
    for i in range(SUMMARIES):
        # Something to report: a visit yesterday that nobody has marked.
        tenant, owner = business(c, f"summary-{i}")
        c.execute(text(
            "WITH sv AS (INSERT INTO services (tenant_id, name, duration_minutes, buffer_minutes, price_minor, currency) "
            "VALUES (:t, 'Haircut', 5, 0, 1, 'INR') RETURNING id), st AS (INSERT INTO staff_members (tenant_id, name) "
            "VALUES (:t, 'Asha') RETURNING id), cu AS (INSERT INTO customers (tenant_id, name, phone) VALUES (:t, 'C', "
            "'+919812300000') RETURNING id) INSERT INTO bookings (tenant_id, service_id, staff_id, customer_id, start_at, end_at, "
            "blocks_until, source, price_minor, currency) SELECT :t, sv.id, st.id, cu.id, now() - interval '1 day', "
            "now() - interval '23 hours', now() - interval '23 hours', 'web', 1, 'INR' FROM sv, st, cu"), {"t": tenant})
        expected["daily_summary"].append(owner)
print(json.dumps(expected))
