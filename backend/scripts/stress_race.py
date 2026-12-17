"""Stress the concurrent-booking race and count every outcome by SQLSTATE.

Each run, 8 threads (or THREADS) try to book the same slot at once; there must be exactly
one success per run. Levels:
  db       raw INSERTs into bookings (the race in test_booking_db.py)
  service  service.create_booking through run_booking_transaction, as the routes do

Usage, from backend/ with the venv active, after pytest has created platform_test:
    python scripts/stress_race.py db 200
    python scripts/stress_race.py service 200
    python scripts/stress_race.py service 100 24    # more threads: more contention, more deadlocks
It adds one throwaway tenant to platform_test (the next pytest run recreates
the database). Set TEST_APP_URL to use another database. See UNDERSTANDING.md.
"""
import collections
import os
import pathlib
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]
APP_URL = os.environ.get("TEST_APP_URL", "postgresql+psycopg://app_user:app_password@localhost:5432/platform_test")
os.environ["DATABASE_URL"] = APP_URL  # app.db builds its engine from this on import
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from app.booking import service  # noqa: E402
from app.booking.customers import CustomerInput  # noqa: E402
from app.booking.errors import BookingError  # noqa: E402
from app.db import tenant_session  # noqa: E402
from booking_factories import (  # noqa: E402
    BOOKING_INSERT, add_customer, add_hours, add_service, add_staff, booking_params, link, random_phone,
)

if len(sys.argv) not in (3, 4) or sys.argv[1] not in ("db", "service"):
    sys.exit("usage: python scripts/stress_race.py db|service RUNS [THREADS]")
LEVEL, RUNS = sys.argv[1], int(sys.argv[2])
THREADS = int(sys.argv[3]) if len(sys.argv) == 4 else 8
eng = create_engine(APP_URL, pool_size=THREADS + 2)

tid = uuid.uuid4()
with tenant_session(tid, bind=eng) as s:
    s.execute(text("INSERT INTO tenants (id, slug, name) VALUES (:id, :s, 'stress')"), {"id": tid, "s": "stress-" + tid.hex[:8]})
    s.execute(text("UPDATE tenants SET timezone = 'UTC', country_code = 'IN', slot_interval_minutes = 30"))
staff = add_staff(eng, tid)
svc = add_service(eng, tid, duration=30)
link(eng, tid, staff, svc)
for wd in range(1, 8):
    add_hours(eng, tid, staff, wd, "00:00", "23:30")
cust = add_customer(eng, tid, phone=random_phone())
BASE = datetime(2031, 1, 6, tzinfo=UTC)  # a Monday, far ahead
NOW = BASE - timedelta(days=1)

outcomes = collections.Counter()
per_run_ok = collections.Counter()
examples = {}
lock = threading.Lock()


def classify(exc):
    if isinstance(exc, DBAPIError):
        orig = exc.orig
        code = getattr(orig, "sqlstate", None)
        name = getattr(getattr(orig, "diag", None), "constraint_name", None)
        return f"{code} {type(orig).__name__}" + (f" ({name})" if name else "")
    if isinstance(exc, BookingError):
        return f"BookingError {exc.code}"
    return f"python {type(exc).__name__}"


for run in range(RUNS):
    start = BASE + timedelta(hours=run)  # one fresh slot per run, 60 min apart (bookings are at most 37 min)
    barrier = threading.Barrier(THREADS)

    def attempt(i, start=start, run=run):
        barrier.wait()
        try:
            if LEVEL == "db":
                with tenant_session(tid, bind=eng) as s:
                    s.execute(BOOKING_INSERT, booking_params(tid, staff, svc, cust, start, minutes=30 + i))
            else:
                req = service.NewBooking(
                    service_id=svc, start_at=start, source="staff", staff_id=staff,
                    customer=CustomerInput(name="Stress", phone=random_phone()),
                )
                service.run_booking_transaction(
                    lambda: tenant_session(tid, bind=eng), lambda s: service.create_booking(s, req, now=NOW)
                )
            outcome = "ok"
        except Exception as exc:  # record everything
            outcome = classify(exc)
            with lock:
                examples.setdefault(outcome, str(exc).splitlines()[0][:200])
        with lock:
            outcomes[outcome] += 1
            if outcome == "ok":
                per_run_ok[run] += 1

    workers = [threading.Thread(target=attempt, args=(i,)) for i in range(THREADS)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=30)
    if any(w.is_alive() for w in workers):
        outcomes["thread stuck > 30 s"] += 1

bad_runs = [r for r in range(RUNS) if per_run_ok[r] != 1]
print(f"level={LEVEL} runs={RUNS} attempts={RUNS * THREADS}")
for k, v in sorted(outcomes.items()):
    print(f"  {v:5d}  {k}")
print(f"  runs without exactly one success: {len(bad_runs)} {bad_runs[:10]}")
for k, v in examples.items():
    print(f"  example [{k}]: {v}")
