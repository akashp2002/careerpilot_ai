import pytest

from app.core.jd_signals import (
    clean_skills,
    employment_type_from_text,
    experience_requirement,
    is_grounded,
    seniority_from_title,
)


@pytest.mark.parametrize("text, expected", [
    ("You have 3-5 years of experience in Python", (3, 5)),
    ("Experience: 2 to 4 Yrs", (2, 4)),
    ("5+ years of hands-on experience", (5, None)),
    ("A minimum of 4 years experience", (4, None)),
    ("At least 2 years working with Go", (2, None)),
    ("Founded 12 years ago. 3–6 years of experience required", (3, 6)),
    ("Must have 7 years experience. 1-2 years with Terraform is a plus", (7, None)),
    ("Freshers welcome", (0, 1)),
    ("Build APIs in Python", None),
    ("We have 40 years of history", None),
    ("Our 10-year-old company. Python", None),
])
def test_experience_requirement(text, expected):
    assert experience_requirement(text) == expected


@pytest.mark.parametrize("title, expected", [
    ("Software Engineer Intern", "entry"),
    ("Associate Director, Engineering", "lead"),
    ("Lead Analyst - Programmatic", "lead"),
    ("Sr. Backend Engineer", "senior"),
    ("Junior Data Analyst", "entry"),
    ("Data Scientist III", None),
    ("Internal Tools Engineer", None),
    ("Product Manager I", None),
    ("Assistant Manager - Internal Audit", None),
    ("Engineering Manager - Backend", "lead"),
    ("Group Product Manager", "lead"),
])
def test_seniority_from_title(title, expected):
    assert seniority_from_title(title) == expected


def test_employment_type():
    assert employment_type_from_text("Data Intern", "") == "internship"
    assert employment_type_from_text("Engineer (Contract)", "") == "contract"
    assert employment_type_from_text("Engineer", "This is a full-time role") == "full-time"
    assert employment_type_from_text("Engineer", "Great team") is None


def test_grounding():
    text = "we deploy on k8s and build data pipelines with apache spark"
    assert is_grounded("Kubernetes", text)          # an alias
    assert is_grounded("Apache Spark", text)
    assert is_grounded("pipeline building", text)   # most words, by stem
    assert not is_grounded("Snowflake", text)
    assert not is_grounded("C", "we use c++ daily")


def test_clean_skills_drops_soft_skills_and_long_phrases():
    text = "python, communication, sql. design and build very large scale distributed data systems"
    assert clean_skills(["Python", "Communication", "SQL",
                         "design and build very large scale distributed data systems"], text, 10) == ["Python", "SQL"]


def test_people_and_attitudes_are_not_skills():
    text = "work with finance stakeholders and business smes; execution mindset; ph.d. preferred; dbt and sql"
    assert clean_skills(["Finance stakeholders", "Business SMEs", "Execution Mindset", "Ph.D.", "dbt", "SQL",
                         "Data Product Owners"], text, 10) == ["dbt", "SQL"]
