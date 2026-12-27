"""Business names: refused at signup when they could become a link, and defused in emails when already stored."""
import json
import re
import uuid

import pytest
from sqlalchemy import text

from app.email.jobs import queue_invitation_email
from app.email.render import render
from app.names import BUSINESS_NAME_MAX, check_business_name, safe_business_name

GOOD = [
    "Acme Hair",
    "Dr. Mehta's Clinic",
    "St. Mary & Sons",
    "A.B. Salon",
    "A.K's Barbers",
    "No.1 Cuts",
    "Salon 24/7 (Pune)",
    "आशा हेयर स्टूडियो",
    "क्\u200dष Salon",  # a joiner, needed in Devanagari
    "x" * BUSINESS_NAME_MAX,
]
BAD = [
    "Visit evil.com now",
    "EVIL.CO.IN",
    "www.evil",
    "http://evil",
    "hxxps://x",
    "pay at 192.168.10.1",
    "mail me@evil",
    "evil\u3002com",  # an ideographic full stop works as a dot in a domain
    "evil\u200d.com",
    "\u0909\u0926\u093e.\u092d\u093e\u0930\u0924",  # an Indic domain
    "Dr.Mehta",  # looks exactly like a domain: the message asks for a space
    "Acme\nYour account is locked",
    "Acme\r\nBcc: x",
    "Acme\u2028x",
    "Acme\x00",
    "Acme\x1b[31m",
    "\u202eemcA",  # right-to-left override
    "Ac\u200bme",
    "",
    "   ",
    "\u200d",
    "x" * (BUSINESS_NAME_MAX + 1),
]


@pytest.mark.parametrize("name", GOOD)
def test_ordinary_names_are_accepted_unchanged(name):
    assert check_business_name(name) == name == safe_business_name(name)


def test_spaces_are_tidied():
    assert check_business_name("  Acme   Hair ") == "Acme Hair"


@pytest.mark.parametrize("name", BAD, ids=ascii)
def test_bad_names_are_refused(name):
    with pytest.raises(ValueError):
        check_business_name(name)


@pytest.mark.parametrize("name", BAD, ids=ascii)
def test_a_stored_bad_name_is_defused_into_one_the_rule_accepts(name):
    safe = safe_business_name(name)
    assert safe and check_business_name(safe) == safe


@pytest.mark.parametrize("name", ["evil.com", "Acme\nlocked", "", "x" * 81])
def test_signup_refuses_a_bad_name_on_its_field_and_creates_nothing(api, owner_engine, name):
    email = f"user-{uuid.uuid4().hex[:10]}@example.com"
    r = api.post("/auth/signup", json={"email": email, "password": "correct horse battery", "business_name": name})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "business_name"]
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM users WHERE email = :e"), {"e": email}).scalar_one() == 0


def test_no_endpoint_edits_the_name_without_the_rule(api, member):
    """Nothing edits it today. If a schema gains a business name, it must use BusinessName."""
    m = member("owner")
    assert api.patch("/booking-settings", json={"name": "evil.com"}, headers=m.headers).status_code == 422
    schemas = json.dumps(api.get("/openapi.json").json()["components"]["schemas"])
    inputs = re.findall(r'"business_name"', schemas)
    assert len(inputs) == 6  # SignupIn, InvitationLookupOut and UnsubscribeOut (output only), each in properties and required


def test_the_invitation_email_defuses_an_old_name(email_jobs):
    name = "<b>Locked</b>\r\nVisit http://evil.com or x@evil.com $accept_url"
    queue_invitation_email(uuid.uuid4(), "a@example.com", "tok", name, "staff")
    (job,) = email_jobs()
    out = render("invitation", job["payload"]["context"])
    for part in (out.subject, out.text, out.html):
        assert "evil.com" not in part and "http://evil" not in part and "@" not in part
    assert "<b>" not in out.html and "&lt;b&gt;" in out.html
    assert "\n" not in job["payload"]["context"]["business_name"]
    assert "Locked" not in out.subject
    assert re.findall(r"https?://\S+", out.text) == ["http://localhost:3000/accept-invite#token=tok"]
