"""Choices for the settings form: timezones, countries and each country's currency.

The server validates timezones against zoneinfo and countries against
phonenumbers, so the lists the form offers come from the same place. Browsers
have their own timezone lists, which differ (Chrome offers Asia/Calcutta, not
Asia/Kolkata), and they know nothing about a country's currency.

Timezones come from tzdata's zone.tab: one current name or more per country
(Asia/Kolkata, Europe/London, Asia/Kuwait), without the old aliases
(Asia/Calcutta, US/Eastern) that zoneinfo also accepts. Those aliases still
pass validation, so a business that stored one keeps working.
"""
from functools import lru_cache
from importlib import resources

import phonenumbers

from .currencies import currency_for_country


@lru_cache(maxsize=1)
def zones_by_country() -> dict[str, tuple[str, ...]]:
    text = resources.files("tzdata.zoneinfo").joinpath("zone.tab").read_text(encoding="utf-8")
    zones: dict[str, list[str]] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        zones.setdefault(fields[0], []).append(fields[2])
    return {country: tuple(names) for country, names in zones.items()}


@lru_cache(maxsize=1)
def booking_options() -> dict:
    by_country = zones_by_country()
    timezones = sorted({zone for names in by_country.values() for zone in names} | {"UTC"})
    countries = [
        {"code": code, "currency": currency_for_country(code), "timezones": list(by_country.get(code, ()))}
        for code in sorted(phonenumbers.SUPPORTED_REGIONS)
    ]
    return {"timezones": timezones, "countries": countries}
