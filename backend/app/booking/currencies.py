"""Currency codes: which are valid, and which a business uses by default.

The data is the Unicode CLDR, shipped with Babel and updated with it. CLDR
uses ISO 4217 codes and records, for each country, which currencies are legal
tender and from when to when. Valid here means "ISO 4217 and legal tender
somewhere today": made-up codes (AEK) and retired ones (DEM, HRK, SLL) are
refused, so a new price is always in a currency people can pay in. Fund and
accounting codes (XDR, USN) are refused too; nothing is priced in them.
"""
from functools import lru_cache

from babel.core import get_global
from babel.numbers import get_territory_currencies


@lru_cache(maxsize=1)
def active_currencies() -> frozenset[str]:
    codes: set[str] = set()
    for territory in get_global("territory_currencies"):
        codes.update(get_territory_currencies(territory, tender=True))
    return frozenset(codes)


def is_active_currency(code: str) -> bool:
    return code in active_currencies()


def currency_for_country(country_code: str | None) -> str | None:
    """The country's legal tender today (IN -> INR), or None without a country.

    A few countries have two (Panama: PAB and USD); CLDR lists the main one first.
    """
    if not country_code:
        return None
    tender = get_territory_currencies(country_code.upper(), tender=True)
    return tender[0] if tender else None
