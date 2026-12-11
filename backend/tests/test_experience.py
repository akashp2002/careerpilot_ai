from datetime import date

import pytest

from app.core.experience import estimate_experience_years, parse_resume_date

TODAY = date(2026, 12, 1)


def month(year, m):
    return year * 12 + m - 1


@pytest.mark.parametrize("text, is_end, expected", [
    ("Jan 2022", False, month(2022, 1)),
    ("January, 2022", False, month(2022, 1)),
    ("Sept 2021", False, month(2021, 9)),
    ("Jan'22", False, month(2022, 1)),
    ("2021-06", False, month(2021, 6)),
    ("06/2021", False, month(2021, 6)),
    ("2020", False, month(2020, 1)),
    ("2020", True, month(2020, 12)),
    ("Present", True, month(2026, 12)),
    ("Till date", True, month(2026, 12)),
    ("Summer 2021", False, month(2021, 1)),
    ("", False, None),
    (None, True, None),
    ("unknown", False, None),
])
def test_parse_resume_date(text, is_end, expected):
    assert parse_resume_date(text, is_end=is_end, today=TODAY) == expected


def test_two_short_internships_are_not_two_years():
    experience = [
        {"start_date": "Jan 2024", "end_date": "Mar 2024"},
        {"start_date": "Jun 2024", "end_date": "Aug 2024"},
    ]
    assert estimate_experience_years(experience, today=TODAY) == 0.5


def test_overlapping_jobs_are_counted_once():
    experience = [
        {"start_date": "Jan 2020", "end_date": "Dec 2022"},   # 3 years
        {"start_date": "Jun 2021", "end_date": "Jun 2022"},   # inside the first
    ]
    assert estimate_experience_years(experience, today=TODAY) == 3.0


def test_ongoing_job_counts_until_today():
    experience = [{"start_date": "Dec 2023", "end_date": "Present"}]
    assert estimate_experience_years(experience, today=TODAY) == 3.08


def test_missing_end_date_is_treated_as_ongoing():
    experience = [{"start_date": "Dec 2025", "end_date": None}]
    assert estimate_experience_years(experience, today=TODAY) == 1.08


def test_undated_jobs_get_partial_credit():
    experience = [{"start_date": None, "end_date": None}, {"start_date": "Jan 2025", "end_date": "Dec 2025"}]
    assert estimate_experience_years(experience, today=TODAY) == 1.5


def test_future_dates_are_capped_at_today():
    experience = [{"start_date": "Jan 2026", "end_date": "Dec 2030"}]
    assert estimate_experience_years(experience, today=TODAY) == 1.0


def test_fresher_gets_capped_project_credit():
    assert estimate_experience_years([], [{"name": "a"}, {"name": "b"}], today=TODAY) == 1.0
    assert estimate_experience_years([], [{"name": str(i)} for i in range(10)], today=TODAY) == 2.0
