"""Rate limits for the auth endpoints, in one place.

Email-based limits apply to any address string, registered or not, so a 429
never reveals whether an account exists.
"""
from ..ratelimit import Limit


def pair(email: str, ip: str) -> tuple[str, str]:
    """Email first, so ratelimit.reset_all(LOGIN_FAILURES_PER_PAIR, email) finds every IP's counter."""
    return (email, ip)


# Login: every attempt counts against the IP. Failures count twice:
# - per (email, IP) pair: 10 in 15 minutes locks that email from that IP only,
#   so an attacker elsewhere cannot lock the real user out;
# - per email across all IPs: 100 in an hour locks the email everywhere, which
#   stops a distributed guessing attack spread over many IPs.
# A success clears only that pair's counter; the global count runs its window.
LOGIN_PER_IP = Limit("login:ip", max=20, window=60)
LOGIN_FAILURES_PER_PAIR = Limit("login:pair:fail", max=10, window=15 * 60)
LOGIN_FAILURES_PER_EMAIL = Limit("login:email:fail", max=100, window=3600)

# Signup: per email it also caps how many "account exists" emails one address
# can be sent by someone else.
SIGNUP_PER_IP = Limit("signup:ip", max=5, window=3600)
SIGNUP_PER_EMAIL = Limit("signup:email", max=3, window=3600)

# Resending the verification email: per logged-in user.
VERIFY_RESEND_PER_USER = Limit("verify:resend:user", max=3, window=3600)

# Password recovery (step 9).
RECOVERY_PER_IP = Limit("recovery:ip", max=5, window=3600)
RECOVERY_PER_EMAIL = Limit("recovery:email", max=3, window=3600)

# Switching business while signed in: per user. Each switch writes a refresh
# token, so a runaway client must not be able to write them without limit.
SWITCH_TENANT_PER_USER = Limit("switch-tenant:user", max=30, window=3600)

# Creating another business: per user. Low, because each business brings its
# own allowance of invitation emails (team/limits.py).
CREATE_BUSINESS_PER_USER = Limit("create-business:user", max=3, window=24 * 3600)
