"""Jobs built on a language the candidate doesn't know must not be recommended."""

import pytest

from app.core import matcher
from app.core.stacks import CandidateStacks, stack_fit, stacks_in_title, title_is_their_stack
from tests.test_matcher_skills import PREFERENCES, PROFILE, _job, fake_model  # noqa: F401 (fixture)

PYTHON_DEV = CandidateStacks(["Python", "Django", "FastAPI", "JavaScript", "REST APIs"], "", "Backend Engineer")


def _fit(title, skills, candidate=PYTHON_DEV):
    return stack_fit({"title": title, "required_skills": skills}, candidate)


@pytest.mark.parametrize("title, skills, expected", [
    ("Senior Backend Engineer", ["REST APIs", "Ruby on Rails"], 0),
    ("Java Backend Developer", ["PostgreSQL", "Python"], 0),       # the title decides
    ("Backend Engineer", ["Node.js/TypeScript", "Redis"], 0.5),    # known, but not their main one
    ("Backend Engineer", ["Java or Python", "Kafka"], 1),
    ("Backend Engineer", ["Go", "Node.js", "Python"], 1),          # one of several is enough
    ("Backend Engineer (Django)", ["Code quality"], 1),
    ("Backend Engineer", ["REST APIs", "Microservices"], None),    # names no language
    ("Backend Engineer", None, None),
])
def test_stack_fit(title, skills, expected):
    assert _fit(title, skills) == expected


def test_a_candidate_with_no_language_is_not_judged_on_it():
    assert _fit("Java Developer", ["Java"], CandidateStacks(["Excel", "Jira"], "", "Product Manager")) is None


def test_asking_for_a_language_makes_it_count():
    skills = ["Python", "Django", "Java"]
    assert _fit("Java Developer", [], CandidateStacks(skills, "", "Backend Engineer")) == 0.5
    assert _fit("Java Developer", [], CandidateStacks(skills, "", "Java Developer")) == 1
    assert _fit("Java Developer", [], CandidateStacks(skills, "", "Backend Engineer", ["Java"])) == 1
    assert _fit("React Developer", [], CandidateStacks(["Python", "Django", "React"], "", "Full Stack Developer")) == 1


@pytest.mark.parametrize("title, expected", [
    ("Go Developer", {"Go"}), ("Senior Software Engineer (Go)", {"Go"}), ("Golang Engineer", {"Go"}),
    ("Ruby Engineer", {"Ruby"}), ("Node Backend Developer", {"JavaScript"}), ("React Developer", {"JavaScript"}),
    ("Go To Market Manager", set()), ("Go-To-Market Engineer", set()), ("SWIFT Payments Analyst", set()),
    ("Backend Engineer", set()), (None, set()),
])
def test_stacks_in_title(title, expected):
    assert stacks_in_title(title) == expected


def test_languages_known_equally_well_both_count():
    both = CandidateStacks(["Python", "React"], "", "Software Engineer")
    assert _fit("Python Developer", [], both) == _fit("React Developer", [], both) == 1


@pytest.mark.parametrize("title, expected", [
    ("Python Developer", True), ("Senior Django Developer", True), ("Python Data Engineer", False),
    ("Java Developer", False), ("Backend Engineer", False), ("Python Trainer", False),
])
def test_title_is_their_stack(title, expected):
    assert title_is_their_stack(title, PYTHON_DEV) is expected


def test_a_data_analyst_is_not_looking_for_python_developer_jobs():
    assert not title_is_their_stack("Python Developer", CandidateStacks(["Python", "SQL"], "", "Data Analyst"))


def test_a_rails_job_is_never_recommended_to_a_python_developer(fake_model, monkeypatch):  # noqa: F811
    """The real case: right title, right city, REST APIs matched, Rails missing."""
    duties = ["Build payment APIs"]
    jobs = [_job("rails", "Backend Engineer", "Bangalore", ["REST APIs", "Ruby on Rails"], key_responsibilities=duties),
            _job("python", "Backend Engineer", "Bangalore", ["REST APIs", "Django"], key_responsibilities=duties)]
    # Cut-offs so low that everything would be a strong match without the rule
    monkeypatch.setattr(matcher, "_weights", {**matcher.DEFAULT_WEIGHTS,
                                              "tiers": {"strong": 0.12, "good": 0.11, "stretch": 0.1}})
    python, rails = matcher.score_jobs(PROFILE, jobs, PREFERENCES)

    assert (python["id"], python["match_tier"]) == ("python", "strong")
    assert (rails["id"], rails["match_tier"]) == ("rails", "stretch")
    assert 40 <= rails["match_score"] < 60  # the number shown agrees with the tier
    assert rails["score_breakdown"]["stack_match"] == 0 and python["score_breakdown"]["stack_match"] == 100


def test_liking_a_job_does_not_lift_it_past_the_limit(fake_model, monkeypatch):  # noqa: F811
    job = _job("rails", "Backend Engineer", "Bangalore", ["Ruby on Rails"])
    monkeypatch.setattr(matcher, "_weights", {**matcher.DEFAULT_WEIGHTS,
                                              "tiers": {"strong": 0.12, "good": 0.11, "stretch": 0.1}})
    [ranked] = matcher.score_jobs(PROFILE, [job], PREFERENCES, votes=[{"job_id": "rails", "verdict": 1, "job": job}])
    assert ranked["match_tier"] == "stretch"
