"""Business names: what a new one may contain, and how to print an old one in an email.

Anyone can sign up, and the platform emails the business name to addresses the
owner types (invitations). A name such as "Account locked, visit evil.com"
would turn those emails into phishing sent from our domain, because mail
clients turn anything that looks like an address into a link. So a name must
not contain a link, a domain, an email address or a line break.

Use the BusinessName type wherever a name is set or edited. safe_business_name
is for emails: names stored before this rule existed may still break it.
safe_name does the same for the other names in booking emails, which have no such rule.
"""
import re
import unicodedata
from typing import Annotated

from pydantic import AfterValidator

BUSINESS_NAME_MAX = 80

# Invisible, but needed to write Hindi, Marathi and other Indic scripts correctly.
_JOINERS = "\u200c\u200d"
# Mail clients and browsers read these as dots in a domain too.
_DOTS = re.compile("[\u3002\uff0e\uff61]")
# A dot with no space after it: "evil.com". "Dr. Mehta" and "A.B. Salon" are fine;
# "Dr.Mehta" looks exactly like a domain, so the message asks for the space.
# The second character after the dot is "not a space" rather than "a letter":
# in Indic domains it can be a vowel sign, which \w does not match.
_DOMAIN = re.compile(r"[^\s.]\.[^\W\d_][^\s.'\u2019]|\d\.\d+\.\d+\.\d")
_LINK = re.compile(r"://|\bwww\.\S|@", re.IGNORECASE)


def _is_control(char: str) -> bool:
    """Line breaks, control characters, and invisible formatting such as right-to-left overrides."""
    return unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp", "Cs") and char not in _JOINERS


def _comparable(name: str) -> str:
    return _DOTS.sub(".", name.translate({ord(c): None for c in _JOINERS}))


def check_business_name(name: str) -> str:
    """The name with outer spaces removed and inner ones collapsed; ValueError says what is wrong."""
    if any(_is_control(c) for c in name.strip(" ")):
        raise ValueError("the name cannot contain line breaks or invisible characters")
    name = " ".join(name.split())
    if not name.translate({ord(c): None for c in _JOINERS}):
        raise ValueError("enter your business name")
    if len(name) > BUSINESS_NAME_MAX:
        raise ValueError(f"use at most {BUSINESS_NAME_MAX} characters")
    comparable = _comparable(name)
    if _LINK.search(comparable) or _DOMAIN.search(comparable):
        raise ValueError(
            "the name cannot contain a web or email address; if it is an abbreviation, put a space after the dot (Dr. Mehta)"
        )
    return name


BusinessName = Annotated[str, AfterValidator(check_business_name)]


def safe_name(name: str, fallback: str) -> str:
    """Any name someone typed (business, service, team member, customer), for an email. One that
    breaks the business-name rule is defused, not hidden: one line, no "://", "@" or "www.", and a
    space after every dot, so nothing in it becomes a link."""
    try:
        return check_business_name(name)
    except ValueError:
        pass
    text = _comparable("".join(" " if _is_control(c) else c for c in name))
    text = re.sub(r"://|@", " ", text).replace(".", ". ")
    text = " ".join(text.split())
    if len(text) > BUSINESS_NAME_MAX:
        text = text[: BUSINESS_NAME_MAX - 1].rstrip() + "…"
    return text or fallback


def safe_business_name(name: str) -> str:
    """A stored business name, for an email or before login (see safe_name)."""
    return safe_name(name, "a business")
