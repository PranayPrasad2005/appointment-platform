"""Rate limits for the public booking routes, in one place (like auth/limits.py).

Every public route is open to anyone, so each counts per client IP. Booking
also counts per (slug, phone), with the phone normalised to E.164 first, so
"+91 98765 43210" and "098765 43210" share one counter. It applies to any
phone, known or not, so a 429 never reveals whether a customer exists.
A refused request still counts: the limits are about attempts, not successes.
"""
from ..ratelimit import Limit

PUBLIC_READS_PER_IP = Limit("public:read:ip", max=120, window=60)  # info, services, availability
PUBLIC_BOOK_PER_IP = Limit("public:book:ip", max=10, window=3600)
PUBLIC_BOOK_PER_PHONE = Limit("public:book:phone", max=5, window=24 * 3600)  # identity: (slug, phone)
PUBLIC_MANAGE_PER_IP = Limit("public:manage:ip", max=30, window=3600)  # manage and cancel share it
