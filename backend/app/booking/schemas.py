"""Request and response bodies for the booking routes: dashboard and public.

Pydantic checks shapes and ranges at the edge (a clear 422 naming the field);
the database checks the same ranges again, so neither can drift into an
invalid row on its own.
"""
import unicodedata
import uuid
from datetime import datetime, time
from functools import lru_cache
from typing import Annotated, ClassVar, Literal
from zoneinfo import available_timezones

import phonenumbers
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from pydantic_core import Url

from .currencies import is_active_currency

Name = Field(min_length=1, max_length=200)


@lru_cache(maxsize=1)
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class _Patch(BaseModel):
    """A PATCH body: fields left out stay as they are; null is refused unless the field allows it."""

    model_config = ConfigDict(extra="forbid")
    nullable: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def _no_null(self):
        for field in self.model_fields_set:
            if getattr(self, field) is None and field not in self.nullable:
                raise ValueError(f"{field} cannot be null")
        return self

    def changes(self) -> dict:
        return self.model_dump(include=self.model_fields_set)


# --- settings ---------------------------------------------------------------------

MAX_REVIEW_LINK = 500


def check_review_link(value: str) -> str:
    """An https address to put in emails to customers. Returns it as a browser reads it.

    pydantic's Url follows the same standard as browsers, so what we store has the host the
    link really opens: letters that only look like others become "xn--...". A user name is
    refused because "https://google.com@evil.example" opens evil.example.
    """
    value = value.strip(" ")
    if any(c.isspace() or c == "\\" or unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("the link cannot contain spaces, backslashes or invisible characters")
    try:
        url = Url(value)
    except ValueError:
        raise ValueError("enter a full web address, e.g. https://g.page/r/your-business/review") from None
    if url.scheme != "https":
        raise ValueError("the link must start with https://")
    if url.username is not None or url.password is not None or "@" in value.split("//", 1)[-1].split("/", 1)[0]:
        raise ValueError("the link cannot contain a user name or password")
    if not url.host or "." not in url.host.strip("."):
        raise ValueError("the link needs a website name, e.g. https://g.page/r/your-business/review")
    if len(str(url)) > MAX_REVIEW_LINK:
        raise ValueError(f"use at most {MAX_REVIEW_LINK} characters")
    return str(url)


ReviewLink = Annotated[str, AfterValidator(check_review_link)]

class BookingSettingsOut(BaseModel):
    timezone: str
    country_code: str | None
    min_lead_minutes: int
    booking_horizon_days: int
    cancel_cutoff_minutes: int
    slot_interval_minutes: int
    public_booking_enabled: bool
    owner_booking_emails: bool = Field(description="Email owners about new and cancelled online bookings")
    reminder_emails: bool = Field(description="Remind customers 24 hours before their visit")
    daily_summary_emails: bool = Field(description="Email owners the day's numbers at 08:00")
    review_request_emails: bool = Field(description="Ask for a review 2 hours after a visit is marked completed")
    no_show_emails: bool = Field(description="Write to a customer the morning after a no-show")
    review_link: str | None = Field(description="Where review requests send customers")
    can_email_customers: bool = Field(
        description="Read-only: an owner has confirmed their email address. Until then customers get no emails"
    )


class EmailPreviewOut(BaseModel):
    subject: str
    text: str
    review_host: str | None = Field(description="Review requests: the website the review link really opens")


class CountryOption(BaseModel):
    code: str = Field(description="Two-letter region code accepted as country_code")
    currency: str | None = Field(description="Default currency for new services in this country")
    timezones: list[str] = Field(description="Current IANA timezones used in this country")


class BookingOptionsOut(BaseModel):
    """Values the settings form offers; they all pass the PATCH validation."""

    timezones: list[str]
    countries: list[CountryOption]


# The defaults of a new tenant (migration 0007). They are also the /docs example, so
# "Try it out" sends harmless values instead of samples Swagger UI makes up from each
# field's range (such as cancel_cutoff_minutes 43200).
SETTINGS_EXAMPLE = {
    "min_lead_minutes": 60,
    "booking_horizon_days": 60,
    "cancel_cutoff_minutes": 1440,
    "slot_interval_minutes": 15,
}
MAX_CANCEL_CUTOFF_MINUTES = 10080  # 7 days; the database checks the same (migration 0012)


class BookingSettingsPatch(_Patch):
    """Change some booking settings. Leave fields out to keep them.

    Combinations are checked against the stored values too: the lead time must be
    shorter than the horizon (empty_booking_window), and the cancellation cutoff no
    longer than the horizon (cancel_cutoff_beyond_horizon).
    """

    model_config = ConfigDict(json_schema_extra={"examples": [SETTINGS_EXAMPLE]})
    nullable: ClassVar[frozenset[str]] = frozenset({"country_code", "review_link"})

    timezone: str | None = Field(default=None, examples=["Asia/Kolkata"])
    country_code: str | None = Field(default=None, examples=["IN"])
    min_lead_minutes: int | None = Field(
        default=None, ge=0, le=43200, examples=[SETTINGS_EXAMPLE["min_lead_minutes"]]
    )
    booking_horizon_days: int | None = Field(
        default=None, ge=1, le=730, examples=[SETTINGS_EXAMPLE["booking_horizon_days"]]
    )
    cancel_cutoff_minutes: int | None = Field(
        default=None, ge=0, le=MAX_CANCEL_CUTOFF_MINUTES, examples=[SETTINGS_EXAMPLE["cancel_cutoff_minutes"]]
    )
    slot_interval_minutes: Literal[5, 10, 15, 20, 30, 60] | None = Field(
        default=None, examples=[SETTINGS_EXAMPLE["slot_interval_minutes"]]
    )
    public_booking_enabled: bool | None = Field(default=None, examples=[True])
    owner_booking_emails: bool | None = Field(default=None, examples=[True])
    reminder_emails: bool | None = Field(default=None, examples=[True])
    daily_summary_emails: bool | None = Field(default=None, examples=[True])
    review_request_emails: bool | None = Field(
        default=None, examples=[False], description="Needs a review_link (review_link_required)"
    )
    no_show_emails: bool | None = Field(default=None, examples=[False])
    review_link: ReviewLink | None = Field(default=None, examples=["https://g.page/r/your-business/review"])

    @field_validator("timezone")
    @classmethod
    def _iana(cls, v):
        if v is not None and v not in _timezones():
            raise ValueError("not an IANA timezone name, e.g. Asia/Kolkata")
        return v

    @field_validator("country_code")
    @classmethod
    def _region(cls, v):
        if v is not None and v.upper() not in phonenumbers.SUPPORTED_REGIONS:
            raise ValueError("not a two-letter country code, e.g. IN")
        return v.upper() if v else v


# --- staff and services ----------------------------------------------------------------

class StaffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Name
    active: bool = True
    user_id: uuid.UUID | None = None


class StaffPatch(_Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"user_id"})
    name: str | None = Field(default=None, min_length=1, max_length=200)
    active: bool | None = None
    user_id: uuid.UUID | None = None


class StaffOut(BaseModel):
    id: uuid.UUID
    name: str
    active: bool
    user_id: uuid.UUID | None
    service_ids: list[uuid.UUID]


class StaffServicesIn(BaseModel):
    service_ids: list[uuid.UUID] = Field(max_length=500)


def _check_currency(v: str | None) -> str | None:
    if v is not None and not is_active_currency(v):
        raise ValueError("not an ISO 4217 currency in use today, e.g. INR")
    return v


CURRENCY_HELP = "ISO 4217 code in use today, upper case"


class ServiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Name
    duration_minutes: int = Field(ge=1, le=720)
    buffer_minutes: int = Field(default=0, ge=0, le=240)
    price_minor: int = Field(ge=0, le=10**12)
    currency: str | None = Field(
        default=None, examples=["INR"],
        description=f"{CURRENCY_HELP}. Leave out to use the currency of the business's country_code (IN: INR).",
    )
    active: bool = True

    _currency = field_validator("currency")(_check_currency)


class ServicePatch(_Patch):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: int | None = Field(default=None, ge=1, le=720)
    buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    price_minor: int | None = Field(default=None, ge=0, le=10**12)
    currency: str | None = Field(default=None, examples=["INR"], description=CURRENCY_HELP)
    active: bool | None = None

    _currency = field_validator("currency")(_check_currency)


class ServiceOut(BaseModel):
    id: uuid.UUID
    name: str
    duration_minutes: int
    buffer_minutes: int
    price_minor: int
    currency: str
    active: bool


# --- hours and exceptions ----------------------------------------------------------------

class HoursInterval(BaseModel):
    weekday: int = Field(ge=1, le=7, description="ISO weekday: 1 = Monday ... 7 = Sunday")
    start_time: time
    end_time: time

    @model_validator(mode="after")
    def _order(self):
        if self.start_time.tzinfo or self.end_time.tzinfo:
            raise ValueError("working hours are local times, without an offset")
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time (overnight shifts are not supported)")
        return self


class WeekIn(BaseModel):
    intervals: list[HoursInterval] = Field(max_length=100)

    @model_validator(mode="after")
    def _no_overlap(self):
        by_day: dict[int, list[HoursInterval]] = {}
        for i in self.intervals:
            by_day.setdefault(i.weekday, []).append(i)
        for day, intervals in by_day.items():
            intervals.sort(key=lambda i: i.start_time)
            for a, b in zip(intervals, intervals[1:]):
                if b.start_time < a.end_time:
                    raise ValueError(f"intervals overlap on weekday {day}")
        return self


class ExceptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    staff_id: uuid.UUID | None = Field(default=None, description="Leave out to close the whole business")
    starts_at: datetime = Field(description="Local time in the business's timezone, without an offset")
    ends_at: datetime
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _local_and_ordered(self):
        if self.starts_at.tzinfo or self.ends_at.tzinfo:
            raise ValueError("starts_at and ends_at are local times: leave out the offset")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class ExceptionOut(BaseModel):
    id: uuid.UUID
    staff_id: uuid.UUID | None
    starts_at: datetime
    ends_at: datetime
    reason: str | None


# --- customers --------------------------------------------------------------------------

class CustomerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Name
    phone: str = Field(min_length=3, max_length=40)
    email: EmailStr | None = None
    whatsapp_opt_in: bool = False


class CustomerPatch(_Patch):
    nullable: ClassVar[frozenset[str]] = frozenset({"email"})
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, min_length=3, max_length=40)
    email: EmailStr | None = None
    whatsapp_opt_in: bool | None = None


class CustomerOut(BaseModel):
    id: uuid.UUID
    name: str
    phone: str
    email: str | None
    whatsapp_opt_in: bool
    created_at: datetime
    updated_at: datetime


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    next_cursor: str | None = Field(description="Pass as ?cursor= for the next page; null on the last page")


# --- availability and bookings ------------------------------------------------------------

class SlotOut(BaseModel):
    start_at: datetime = Field(description="UTC")
    end_at: datetime = Field(description="UTC, without the buffer")
    start_local: str = Field(description="The same instant in the business's timezone, with its offset")
    staff_ids: list[uuid.UUID]


class AvailabilityOut(BaseModel):
    timezone: str
    slots: list[SlotOut]


class CustomerDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Name
    phone: str = Field(min_length=3, max_length=40)
    email: EmailStr | None = None


class BookingIn(BaseModel):
    """Dashboard booking. Give customer_id for a known customer, or customer details (matched by phone)."""

    model_config = ConfigDict(extra="forbid")
    service_id: uuid.UUID
    start_at: AwareDatetime
    staff_id: uuid.UUID | None = Field(default=None, description="Leave out to let the system pick a free staff member")
    customer_id: uuid.UUID | None = None
    customer: CustomerDetails | None = None
    note: str | None = Field(default=None, max_length=1000)
    source: Literal["staff", "chat", "voice"] = "staff"
    contact_email: EmailStr | None = Field(
        default=None,
        description="With customer_id: send this booking's emails here instead of the address on file, "
        "which is not changed. With customer details, use customer.email",
    )
    email_customer: bool = Field(default=True, description="False: send the customer no emails about this booking")

    @model_validator(mode="after")
    def _one_customer(self):
        if (self.customer_id is None) == (self.customer is None):
            raise ValueError("give either customer_id or customer")
        if self.contact_email and self.customer:
            raise ValueError("with customer details, use customer.email instead of contact_email")
        return self


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=500)


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["completed", "no_show"]


class BookingOut(BaseModel):
    id: uuid.UUID
    service_id: uuid.UUID
    service_name: str
    staff_id: uuid.UUID
    staff_name: str
    customer_id: uuid.UUID
    customer_name: str
    customer_phone: str
    customer_email: str | None
    contact_name: str | None = Field(description="The name typed when booking, if any")
    contact_email: str | None = Field(description="The email given for this booking, if any; its emails go here")
    email_customer: bool = Field(description="False: staff switched the customer's emails off for this booking")
    customer_note: str | None
    start_at: datetime
    end_at: datetime
    blocks_until: datetime = Field(description="end_at plus the service's buffer: the time stays blocked until then")
    status: str
    source: str
    price_minor: int
    currency: str
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    cancelled_at: datetime | None
    cancelled_by: str | None
    cancelled_by_user_id: uuid.UUID | None
    cancel_reason: str | None
    status_changed_at: datetime | None = Field(description="When it was last marked completed or no_show")
    follow_up_sent: bool = Field(description="The customer was emailed about the outcome, so it can no longer change")


class BookingPage(BaseModel):
    items: list[BookingOut]
    next_cursor: str | None


# --- public booking pages (no login) -------------------------------------------------------
# These never carry stored customer fields: a response must look the same
# whether the phone given was already on file or not (see public_routes.py).

ManageToken = Field(min_length=20, max_length=200)


class PublicInfoOut(BaseModel):
    name: str
    timezone: str
    country_code: str | None = Field(description="Default region for phone numbers typed without +")
    calling_code: int | None = Field(description="That country's calling code, e.g. 91 for IN")
    min_lead_minutes: int
    booking_horizon_days: int
    cancel_cutoff_minutes: int
    emails_customers: bool = Field(description="Whether a booking with an email address gets a confirmation email")


class PublicStaffOut(BaseModel):
    id: uuid.UUID
    name: str


class PublicServiceOut(BaseModel):
    id: uuid.UUID
    name: str
    duration_minutes: int
    price_minor: int
    currency: str
    staff: list[PublicStaffOut] = Field(description="Active staff who perform it; pick one or leave staff_id out")


class PublicBookingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_id: uuid.UUID
    start_at: AwareDatetime
    staff_id: uuid.UUID | None = Field(default=None, description="Leave out for any free staff member")
    customer: CustomerDetails
    note: str | None = Field(default=None, max_length=1000)


class PublicBookingOut(BaseModel):
    booking_id: uuid.UUID
    status: str
    service_name: str
    staff_name: str
    start_at: datetime
    end_at: datetime
    start_local: str
    cancellable_until: datetime = Field(description="After this, online cancellation is refused (too_late)")


class PublicCreatedOut(PublicBookingOut):
    manage_token: str = Field(description="Shown once; only its hash is stored")
    manage_url: str = Field(description="The token is in the #fragment, so it never reaches a server log")


class PublicManageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = ManageToken


class PublicCancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = ManageToken
    reason: str | None = Field(default=None, max_length=500)
