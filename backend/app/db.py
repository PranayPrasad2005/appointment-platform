"""Database access. Every tenant-owned query must run inside tenant_session()."""
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from .config import settings

# The app engine uses the restricted role, so row-level security always applies.
engine = create_engine(settings.database_url, pool_pre_ping=True)


@contextmanager
def scoped_session(
    tenant_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None, bind=None
) -> Iterator[Session]:
    """One transaction with app.tenant_id and/or app.user_id set.

    set_config(..., true) is transaction-local, so neither value can leak to
    the next request that reuses this pooled connection. A value left unset
    stays NULL, and policies that compare against it match nothing.
    """
    with Session(bind or engine) as session, session.begin():
        session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true), set_config('app.user_id', :uid, true)"),
            {"tid": str(tenant_id) if tenant_id else "", "uid": str(user_id) if user_id else ""},
        )
        yield session


@contextmanager
def tenant_session(tenant_id: uuid.UUID, user_id: uuid.UUID | None = None, bind=None) -> Iterator[Session]:
    """One transaction scoped to one tenant, and to the logged-in user if given."""
    with scoped_session(tenant_id=tenant_id, user_id=user_id, bind=bind) as session:
        yield session


@contextmanager
def user_session(user_id: uuid.UUID, bind=None) -> Iterator[Session]:
    """One transaction for one user with no tenant: signup, password reset."""
    with scoped_session(user_id=user_id, bind=bind) as session:
        yield session


def set_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """Switch the current transaction to a tenant (signup creates one mid-transaction)."""
    session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


def set_user(session: Session, user_id: uuid.UUID) -> None:
    """Act as a user for the rest of this transaction (after a token has proved who it is)."""
    session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
