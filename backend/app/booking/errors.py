"""Booking errors. Each carries its HTTP status and a stable machine-readable code.

main.py turns any BookingError into {"detail": ..., "code": ...} with that
status, so the service layer never imports FastAPI and the routes stay thin.
"""


class BookingError(Exception):
    status = 400
    code = "booking_error"
    message = "the request could not be completed"
    headers: dict[str, str] = {}  # extra response headers, e.g. Retry-After

    def __init__(self, message: str | None = None, **extra):
        super().__init__(message or self.message)
        self.detail = message or self.message
        self.extra = extra  # more fields for the JSON body, e.g. existing_id


class NotFound(BookingError):
    status, code, message = 404, "not_found", "not found"


class ServiceUnavailable(BookingError):
    status, code, message = 404, "service_unavailable", "service not found or not active"


class StaffUnavailable(BookingError):
    status, code, message = 422, "staff_unavailable", "that staff member does not offer this service"


class SlotUnavailable(BookingError):
    """The time is not an open slot: outside hours, off the slot grid, or outside the booking window."""
    status, code, message = 409, "slot_unavailable", "that time is not available"


class SlotTaken(BookingError):
    """The slot was open but another booking took it first (the exclusion constraint said no)."""
    status, code, message = 409, "slot_taken", "that time was just booked by someone else"


class InvalidIdempotencyKey(BookingError):
    status, code, message = 422, "invalid_idempotency_key", "Idempotency-Key must be 16-128 printable characters"


class IdempotencyKeyRequired(BookingError):
    status, code, message = 400, "idempotency_key_required", "send an Idempotency-Key header (16-128 characters)"


class IdempotencyKeyReused(BookingError):
    status, code, message = 422, "idempotency_key_reused", "this Idempotency-Key was used for a different request"


class TooLate(BookingError):
    status, code, message = 409, "too_late", "it is too late to cancel this booking online; please contact the business"


class InvalidTransition(BookingError):
    status, code, message = 409, "invalid_transition", "the booking is not in a state that allows this"


class FollowUpSent(BookingError):
    status, code = 409, "follow_up_sent"
    message = "the customer has already been emailed about this visit, so its outcome can no longer change"


class InvalidLink(BookingError):
    status, code, message = 400, "invalid_link", "invalid or expired link"


class InvalidPhone(BookingError):
    status, code, message = 422, "invalid_phone", "enter a valid phone number, with the country code"


class InvalidInput(BookingError):
    status, code, message = 422, "invalid_input", "invalid input"


class EmptyBookingWindow(InvalidInput):
    """Lead time at least as long as the horizon: no start time could ever be both early and late enough."""
    code = "empty_booking_window"
    message = "min_lead_minutes must be shorter than booking_horizon_days, or customers can never book"


class CancelCutoffBeyondHorizon(InvalidInput):
    """A cutoff longer than the horizon: every booking would be inside it from the moment it is made."""
    code = "cancel_cutoff_beyond_horizon"
    message = "cancel_cutoff_minutes cannot be longer than booking_horizon_days, or no booking could be cancelled online"


class ReviewLinkRequired(InvalidInput):
    code = "review_link_required"
    message = "set a review link first, or switch review requests off before removing it"


class CurrencyRequired(InvalidInput):
    """A new service without a currency, in a business with no country_code to take one from."""
    code = "currency_required"
    message = "send a currency, or set the business's country_code so new services use its currency"


class DuplicatePhone(BookingError):
    """Dashboard only: a customer with this phone already exists in the tenant."""
    status, code, message = 409, "duplicate_phone", "a customer with this phone number already exists"

    def __init__(self, existing_id):
        super().__init__(existing_id=str(existing_id))


class TryAgain(BookingError):
    """The database kept aborting the booking transaction (deadlock or serialization failure)."""
    status, code, message = 503, "try_again", "the booking could not be completed right now; please try again"
    headers = {"Retry-After": "1"}  # a deadlock clears at once; a second later is plenty
