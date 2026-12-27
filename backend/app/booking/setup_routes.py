"""Dashboard routes for setting a business up: booking settings, staff, services, hours, time off.

Reads are open to every member (staff need to see services and hours); writes
need owner or manager. Handlers are thin: validation in schemas.py, SQL in
catalog.py.
"""
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status

from ..auth.deps import CurrentUser, current_user
from ..automation import emails as automation_emails
from . import catalog
from .options import booking_options
from .deps import manager, session_for, utc_now
from .schemas import (
    BookingOptionsOut,
    BookingSettingsOut,
    BookingSettingsPatch,
    EmailPreviewOut,
    ExceptionIn,
    ExceptionOut,
    HoursInterval,
    ReviewLink,
    ServiceIn,
    ServiceOut,
    ServicePatch,
    StaffIn,
    StaffOut,
    StaffPatch,
    StaffServicesIn,
    WeekIn,
)

router = APIRouter(tags=["booking setup"])


# --- settings -----------------------------------------------------------------------

@router.get("/booking-settings")
def get_settings(user: CurrentUser = Depends(current_user)) -> BookingSettingsOut:
    with session_for(user) as s:
        return catalog.get_settings(s)


@router.get("/booking-settings/options")
def get_settings_options(user: CurrentUser = Depends(current_user)) -> BookingOptionsOut:
    """Timezones, countries and each country's default currency, for the settings and service forms."""
    return BookingOptionsOut(**booking_options())


@router.patch("/booking-settings")
def patch_settings(body: BookingSettingsPatch, user: CurrentUser = Depends(manager)) -> BookingSettingsOut:
    with session_for(user) as s:
        return catalog.update_settings(s, body.changes())


@router.get("/booking-settings/automations/{kind}/preview")
def preview_automation(
    kind: Literal["reminder", "review_request", "no_show", "daily_summary"],
    review_link: ReviewLink | None = Query(default=None, description="Preview with this link before saving it"),
    user: CurrentUser = Depends(manager),
) -> EmailPreviewOut:
    """An automatic email as customers (or owners) get it, about an invented visit. Sends nothing."""
    with session_for(user) as s:
        rendered = automation_emails.preview(s, kind, utc_now(), review_link)
        saved = catalog.get_settings(s).review_link
    host = automation_emails.link_host(review_link or saved) if kind == "review_request" else None
    return EmailPreviewOut(subject=rendered.subject, text=rendered.text, review_host=host)


# --- staff ------------------------------------------------------------------------------

@router.get("/staff")
def list_staff(user: CurrentUser = Depends(current_user)) -> list[StaffOut]:
    with session_for(user) as s:
        return catalog.list_staff(s)


@router.post("/staff", status_code=status.HTTP_201_CREATED)
def create_staff(body: StaffIn, user: CurrentUser = Depends(manager)) -> StaffOut:
    with session_for(user) as s:
        return catalog.create_staff(s, user.tenant_id, body)


@router.get("/staff/{staff_id}")
def get_staff(staff_id: uuid.UUID, user: CurrentUser = Depends(current_user)) -> StaffOut:
    with session_for(user) as s:
        return catalog.get_staff(s, staff_id)


@router.patch("/staff/{staff_id}")
def patch_staff(staff_id: uuid.UUID, body: StaffPatch, user: CurrentUser = Depends(manager)) -> StaffOut:
    """Deactivate with {"active": false}: staff are never deleted, their bookings refer to them."""
    with session_for(user) as s:
        return catalog.update_staff(s, staff_id, body.changes())


@router.put("/staff/{staff_id}/services")
def put_staff_services(staff_id: uuid.UUID, body: StaffServicesIn, user: CurrentUser = Depends(manager)) -> StaffOut:
    """Replace the list of services this staff member performs."""
    with session_for(user) as s:
        return catalog.set_staff_services(s, user.tenant_id, staff_id, body.service_ids)


@router.get("/staff/{staff_id}/hours")
def get_hours(staff_id: uuid.UUID, user: CurrentUser = Depends(current_user)) -> list[HoursInterval]:
    with session_for(user) as s:
        return catalog.get_hours(s, staff_id)


@router.put("/staff/{staff_id}/hours")
def put_hours(staff_id: uuid.UUID, body: WeekIn, user: CurrentUser = Depends(manager)) -> list[HoursInterval]:
    """Replace the whole weekly schedule. Local times in the business's timezone."""
    with session_for(user) as s:
        return catalog.replace_hours(s, user.tenant_id, staff_id, body.intervals)


# --- services ------------------------------------------------------------------------------

@router.get("/services")
def list_services(user: CurrentUser = Depends(current_user)) -> list[ServiceOut]:
    with session_for(user) as s:
        return catalog.list_services(s)


@router.post("/services", status_code=status.HTTP_201_CREATED)
def create_service(body: ServiceIn, user: CurrentUser = Depends(manager)) -> ServiceOut:
    with session_for(user) as s:
        return catalog.create_service(s, user.tenant_id, body)


@router.get("/services/{service_id}")
def get_service(service_id: uuid.UUID, user: CurrentUser = Depends(current_user)) -> ServiceOut:
    with session_for(user) as s:
        return catalog.get_service(s, service_id)


@router.patch("/services/{service_id}")
def patch_service(service_id: uuid.UUID, body: ServicePatch, user: CurrentUser = Depends(manager)) -> ServiceOut:
    """Deactivate with {"active": false}. Existing bookings keep their duration and price."""
    with session_for(user) as s:
        return catalog.update_service(s, service_id, body.changes())


# --- availability exceptions ---------------------------------------------------------------------

@router.get("/availability-exceptions")
def list_exceptions(
    from_: date | None = Query(default=None, alias="from"),
    to: date | None = None,
    staff_id: uuid.UUID | None = None,
    user: CurrentUser = Depends(current_user),
) -> list[ExceptionOut]:
    with session_for(user) as s:
        return catalog.list_exceptions(s, from_, to, staff_id)


@router.post("/availability-exceptions", status_code=status.HTTP_201_CREATED)
def create_exception(body: ExceptionIn, user: CurrentUser = Depends(manager)) -> ExceptionOut:
    with session_for(user) as s:
        return catalog.create_exception(s, user.tenant_id, body)


@router.delete("/availability-exceptions/{exception_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exception(exception_id: uuid.UUID, user: CurrentUser = Depends(manager)) -> Response:
    with session_for(user) as s:
        catalog.delete_exception(s, exception_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
