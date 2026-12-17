"""Phone numbers in, E.164 out.

Customers are deduplicated by phone, so every number must be stored in one
canonical form: "+919876543210", never "098765 43210" or "+91-98765-43210".
The tenant's country_code is the default region, so a local number typed
without a country code is read as a number in the business's own country.
Without a country_code only numbers starting with "+" are accepted.
"""
import phonenumbers

from .errors import InvalidPhone


def normalize_phone(raw: str, default_region: str | None) -> str:
    if not raw or len(raw) > 40:
        raise InvalidPhone
    try:
        number = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        raise InvalidPhone from None
    if not phonenumbers.is_valid_number(number):
        raise InvalidPhone
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
