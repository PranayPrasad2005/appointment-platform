"""The currency data behind service validation and defaults (no database)."""
import pytest

from app.booking.currencies import active_currencies, currency_for_country, is_active_currency


@pytest.mark.parametrize("code", ["INR", "USD", "EUR", "GBP", "JPY", "AED", "SGD", "XOF", "ZAR"])
def test_currencies_in_use_are_active(code):
    assert is_active_currency(code)


@pytest.mark.parametrize("code", ["AEK", "DEM", "FRF", "HRK", "SLL", "XDR", "USN", "inr", "", "INRR"])
def test_made_up_retired_and_fund_codes_are_not(code):
    assert not is_active_currency(code)


def test_the_list_is_plausible():
    # About 150-160 currencies circulate; a much smaller or larger set means the data source changed.
    assert 140 <= len(active_currencies()) <= 180


@pytest.mark.parametrize(
    "country,currency",
    [("IN", "INR"), ("in", "INR"), ("US", "USD"), ("GB", "GBP"), ("AE", "AED"), ("DE", "EUR"), ("JP", "JPY"), ("BT", "INR")],
)
def test_country_currency(country, currency):
    assert currency_for_country(country) == currency


@pytest.mark.parametrize("country", [None, "", "XX"])
def test_no_country_gives_no_currency(country):
    assert currency_for_country(country) is None
