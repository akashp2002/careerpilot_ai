import pytest

from app.core.matcher import meets_salary_requirement

PREFS = {"salary_min": 600_000, "salary_currency": "INR"}


@pytest.mark.parametrize("job, expected", [
    ({"salary_min": 300_000, "salary_max": 500_000, "salary_currency": "INR"}, False),
    ({"salary_min": 500_000, "salary_max": 900_000, "salary_currency": "INR"}, True),
    ({"salary_min": 400_000, "salary_max": None, "salary_currency": "INR"}, False),
    ({"salary_min": None, "salary_max": None, "salary_currency": "INR"}, True),
    # $80k is far above a 6 lakh INR minimum: not comparable, so kept
    ({"salary_min": 60_000, "salary_max": 80_000, "salary_currency": "USD"}, True),
    # jobs cached before currencies existed are compared as before
    ({"salary_min": 300_000, "salary_max": 500_000}, False),
])
def test_salary_filter(job, expected):
    assert meets_salary_requirement(job, PREFS) is expected


def test_no_minimum_means_no_filter():
    assert meets_salary_requirement({"salary_max": 1, "salary_currency": "INR"}, {}) is True
