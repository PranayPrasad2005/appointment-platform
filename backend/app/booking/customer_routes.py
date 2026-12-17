"""Dashboard routes for customers. Owner and manager only.

Staff users do not get the customer list; they see the name and phone of the
customers on their own bookings, through the booking routes.
"""
import uuid

from fastapi import APIRouter, Depends, Query, status

from ..auth.deps import CurrentUser
from . import customers
from .deps import manager, session_for
from .schemas import CustomerIn, CustomerOut, CustomerPage, CustomerPatch

router = APIRouter(prefix="/customers", tags=["customers"])


@router.get("")
def search(
    q: str | None = Query(default=None, max_length=100, description="Part of a name, phone digits, or an email"),
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=50, ge=1, le=100),
    user: CurrentUser = Depends(manager),
) -> CustomerPage:
    with session_for(user) as s:
        return customers.search_customers(s, q, cursor, limit)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": 'Phone already used: {"code": "duplicate_phone", "existing_id": ...}'}},
)
def create(body: CustomerIn, user: CurrentUser = Depends(manager)) -> CustomerOut:
    with session_for(user) as s:
        return customers.create_customer(s, user.tenant_id, body)


@router.get("/{customer_id}")
def get(customer_id: uuid.UUID, user: CurrentUser = Depends(manager)) -> CustomerOut:
    with session_for(user) as s:
        return customers.get_customer(s, customer_id)


@router.patch("/{customer_id}")
def patch(customer_id: uuid.UUID, body: CustomerPatch, user: CurrentUser = Depends(manager)) -> CustomerOut:
    with session_for(user) as s:
        return customers.update_customer(s, customer_id, body.changes())
