"""Database access. Every tenant-owned query must run inside tenant_session()."""
import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from .config import settings

# The app engine uses the restricted role, so row-level security always applies.
engine = create_engine(settings.database_url, pool_pre_ping=True)


@contextmanager
def tenant_session(tenant_id: uuid.UUID, bind=None) -> Iterator[Session]:
    """One transaction scoped to one tenant.

    set_config(..., true) is transaction-local, so the tenant id cannot leak to
    the next request that reuses this pooled connection.
    """
    with Session(bind or engine) as session:
        with session.begin():
            session.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            yield session
