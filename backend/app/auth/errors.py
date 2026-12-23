"""Refusals of POST /auth/businesses: a status, a stable code and a message.

They extend BookingError because main.py already turns that into
{"detail", "code"} for every route.
"""
from ..booking.errors import BookingError


class EmailNotVerified(BookingError):
    status, code, message = 403, "email_not_verified", "confirm your email address before creating a business"


class BusinessNameTaken(BookingError):
    status, code, message = 409, "business_name_taken", "you already own a business with this name"
