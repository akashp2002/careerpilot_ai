"""Currencies of job-board salaries and of the user's salary preference."""

import os

# Adzuna reports salaries in the currency of the country being searched.
ADZUNA_COUNTRY_CURRENCY = {
    "at": "EUR", "au": "AUD", "be": "EUR", "br": "BRL", "ca": "CAD", "ch": "CHF",
    "de": "EUR", "es": "EUR", "fr": "EUR", "gb": "GBP", "in": "INR", "it": "EUR",
    "mx": "MXN", "nl": "EUR", "nz": "NZD", "pl": "PLN", "sg": "SGD", "us": "USD",
    "za": "ZAR",
}

# RemoteOK salaries are annual, in US dollars.
REMOTEOK_CURRENCY = "USD"


def currency_for_adzuna_country(country_code: str) -> str:
    return ADZUNA_COUNTRY_CURRENCY.get((country_code or "").lower(), "USD")


def preference_currency() -> str:
    """Currency of the salary the user types in.

    The app searches one Adzuna market, so it's that market's currency.
    Read at call time, so it doesn't depend on when .env was loaded.
    """
    return currency_for_adzuna_country(os.getenv("ADZUNA_COUNTRY", "in"))
