"""Rate limits for invitations. Each invitation or resend is an email to an address someone typed."""
from ..ratelimit import Limit

DAY = 24 * 3600

# Emails one business may cause per day: new invitations and resends together.
INVITE_PER_TENANT = Limit("invite:tenant", max=20, window=DAY)
# Resends of one invitation.
RESEND_PER_INVITATION = Limit("invite:resend", max=3, window=DAY)
# Per invited address, across all businesses: signup is open, so one person
# could otherwise use many businesses to flood a mailbox.
INVITE_PER_EMAIL = Limit("invite:email", max=5, window=DAY)

# Opening and accepting an invitation needs no login. Tokens cannot be guessed;
# this only stops the endpoints from being hammered.
OPEN_PER_IP = Limit("invite:open:ip", max=30, window=60)
