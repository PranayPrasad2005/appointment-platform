"""The access token for a number: the only place that knows where tokens come from.

Today one number is connected, Meta's test number, and its token is in the
environment. Once businesses connect their own numbers (Embedded Signup, before
launch), each number has its own token. It then belongs here: read one encrypted
credential by number_id, under the business's row-level security, and decrypt it
with a key from the environment. Nothing else has to change.
"""
import uuid

from ..config import settings


def token_for(tenant_id: uuid.UUID, number_id: uuid.UUID) -> str:
    return settings.whatsapp_access_token
