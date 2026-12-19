"""Skills the user insists on, checked against each posting."""

import pytest

from app.agents import jd_analysis, reflection, runner
from app.agents.diagnosis import suggestions
from app.core import matcher
from app.core.job_analyzer import rules_analysis
from app.core.must_haves import check_skills, overall, posting_skills, read_posting, skill_state

PROFILE = {"basics": {"location": "Pune"}, "skills": ["Python", "Django", "AWS", "SQL"], "projects": [], "education": [],
           "experience": [{"title": "Backend Engineer", "company": "X", "start": "Jan 2023", "end": "Present",
                           "bullets": ["Built Django APIs on AWS"]}]}


def _read(text, title="Backend Engineer", whole=True):
    return {"title": title, "posting_skills": read_posting(title, text, whole)}


@pytest.mark.parametrize("skill, text, expected", [
    ("Python", "We use Python and Docker", "met"),
    ("fast api", "We use FastAPI", "met"),
    ("Python", "Services in Django", "met"),          # a framework means its language
    ("FastAPI", "Services in Python", "missing"),     # but not the other way round
    ("AWS", "Files on Amazon S3", "met"),
    ("SQL", "PostgreSQL databases", "met"),
    ("JavaScript", "Java services", "missing"),
    ("Swift", "Objective-C and Kotlin", "missing"),
    ("React", "Experience with React and Docker", "met"),
    ("React", "React to incidents, Docker", "missing"),
    ("Go", "Go above and beyond. Docker", "unknown"),  # perhaps just a word
    ("Go", "Docker and Kubernetes", "missing"),
    ("Python or Java", "Java and Docker", "met"),
    ("Python or Go", "Java and Docker", "missing"),
    ("Python", "A great place to work", "unknown"),    # names no technology at all
    ("SAP FICO", "Java and Docker", "unknown"),        # not a skill the app knows
])
def test_a_whole_posting(skill, text, expected):
    assert skill_state(skill, _read(text)) == expected


def test_a_short_excerpt_never_counts_as_missing():
    assert skill_state("FastAPI", _read("Python developer with Docker...", whole=False)) == "unknown"
    assert skill_state("Python", _read("Python developer...", whole=False)) == "met"


def test_a_technology_in_the_title_counts():
    assert skill_state("Go", _read("Docker", title="Go Developer")) == "met"


def test_what_the_model_read_counts_too():
    job = {"required_skills": ["Go or Rust"], "preferred_skills": ["AWS"], "posting_skills": None}
    assert [skill_state(s, job) for s in ("Go", "AWS", "Python")] == ["met", "met", "unknown"]


def test_a_skill_outside_the_taxonomy_is_looked_for_by_name():
    listing = {"title": "Consultant", "description": "SAP FICO and Excel"}
    assert skill_state("SAP FICO", {"posting_skills": posting_skills(listing, ["SAP FICO"])}) == "met"


def test_one_missing_skill_decides():
    checks = check_skills(_read("Python on AWS"), ["python", "AWS", "FastAPI"])
    assert checks == [{"name": "Python", "state": "met"}, {"name": "AWS", "state": "met"},
                      {"name": "FastAPI", "state": "missing"}]
    assert overall(checks) == "missing"
    assert overall([]) is None


def _analyzed(id, text, whole=True, title="Backend Engineer", **extra):
    listing = {"id": id, "source": "company", "title": title, "company": id, "location": "Pune",
               "description": text, "posting_skills": read_posting(title, text, whole), **extra}
    return rules_analysis(listing).model_dump()


JOBS = [
    _analyzed("lacks", "Python, Django, AWS and SQL"),
    _analyzed("short", "Python, Django, AWS and SQL", whole=False),
    _analyzed("has", "Python, FastAPI, Kafka, Terraform and Scala", title="Platform Engineer"),
]


def test_jobs_with_every_must_have_come_first_and_ones_missing_it_last():
    prefs = {"role": "Backend Engineer", "locations": ["Pune"]}
    plain = matcher.score_jobs(PROFILE, JOBS, prefs)
    assert plain[-1]["id"] == "has"  # the poorest fit, when nothing is insisted on
    assert {j["must_have_state"] for j in plain} == {None}

    ranked = matcher.score_jobs(PROFILE, JOBS, {**prefs, "must_have_skills": ["FastAPI"]})
    assert [(j["id"], j["must_have_state"]) for j in ranked] == [("has", "met"), ("short", "unknown"), ("lacks", "missing")]
    # The score still says how well the job fits the resume
    assert {j["id"]: j["match_score"] for j in ranked} == {j["id"]: j["match_score"] for j in plain}
    assert "posting_skills" not in ranked[0]


def test_a_preferred_skill_adds_a_little_and_removes_nothing():
    prefs = {"role": "Backend Engineer", "locations": ["Pune"]}
    plain = {j["id"]: j["match_score"] for j in matcher.score_jobs(PROFILE, JOBS, prefs)}
    liked = {j["id"]: j for j in matcher.score_jobs(PROFILE, JOBS, {**prefs, "nice_to_have_skills": ["FastAPI"]})}
    assert len(liked) == 3 and liked["has"]["must_have_state"] is None
    assert plain["has"] < liked["has"]["match_score"] < plain["has"] + 15
    assert liked["lacks"]["match_score"] == plain["lacks"]


def test_pay_is_confirmed_only_when_listed_in_the_same_currency():
    prefs = {"salary_min": 1_200_000, "salary_currency": "INR"}
    assert matcher.pay_state({"salary_max": 1_500_000, "salary_currency": "INR"}, prefs) == "met"
    assert matcher.pay_state({"salary_min": 90_000, "salary_currency": "USD"}, prefs) == "unknown"
    assert matcher.pay_state({}, prefs) == "unknown"
    assert matcher.pay_state({}, {}) is None


def _ranked(id, state, tier="good", missing=()):
    return {"id": id, "title": "Backend Engineer", "match_tier": tier, "match_score": 70 if tier == "good" else 30,
            "must_have_state": state, "must_haves": [{"name": name, "state": "missing"} for name in missing]}


def test_jobs_missing_a_must_have_are_not_good_matches():
    ranked = [_ranked("a", "met"), *(_ranked(f"m{i}", "missing", missing=["FastAPI"]) for i in range(6))]
    state = {"ranked_jobs": ranked, "analyzed_jobs": ranked, "preferences": {"role": "Backend Engineer"}, "plan": {},
             "candidate_profile": PROFILE, "search_round": 0, "search_log": []}
    entry = reflection.reflect_node(state)["search_log"][0]
    assert (entry["strong_matches"], entry["decision"]) == (1, "broaden")
    assert runner.summarize({"preferences": {}, "ranked_jobs": ranked})["good"] == 1


def test_a_short_search_offers_to_drop_the_skill_that_keeps_most_out():
    ranked = [_ranked("a", "missing", missing=["FastAPI"]), _ranked("b", "missing", missing=["FastAPI"]),
              _ranked("c", "missing", missing=["AWS"]), _ranked("d", "missing", missing=["AWS", "FastAPI"]),
              _ranked("e", "missing", tier="weak", missing=["AWS"])]
    offers = suggestions({"ranked_jobs": ranked, "analyzed_jobs": ranked, "preferences": {}, "plan": {}})
    assert {"text": "Don't insist on FastAPI (2 more good matches)",
            "request": "FastAPI is no longer a must-have skill"} in offers


async def test_analysis_keeps_what_the_posting_names(monkeypatch):
    """Cached or fresh, so a must-have added later can be checked without the text."""
    saved = []

    async def cached(jobs):
        return {("c", "adzuna"): {"required_skills": ["Python"]}}

    async def analyze(batch):
        return [rules_analysis(job) for job in batch]

    async def save(jobs):
        saved.extend(jobs)

    monkeypatch.setattr(jd_analysis, "get_cached_analyses", cached)
    monkeypatch.setattr(jd_analysis, "analyze_job_batch", analyze)
    monkeypatch.setattr(jd_analysis, "save_to_cache", save)
    listings = [{"id": i, "source": "adzuna", "title": "Backend Engineer", "company": i, "description": "Uses FastAPI"}
                for i in ("c", "f")]
    result = await jd_analysis.jd_analysis_node({"raw_listings": listings, "preferences": {}, "candidate_profile": PROFILE})
    assert [j["posting_skills"]["named"] for j in result["analyzed_jobs"]] == [["FastAPI"], ["FastAPI"]]
