"""The analysis cache: kept by what a posting says, not by its id. Redis is faked."""

import json

import pytest

from app.agents import jd_analysis
from app.core import job_analyzer, job_cache

ASKS_PYTHON = "We need Python.\nYou will build APIs."


class FakeRedis:
    def __init__(self):
        self.data, self.ttl = {}, None

    async def mget(self, *keys):
        assert len(set(keys)) == len(keys)
        return [self.data.get(key) for key in keys]

    def pipeline(self):
        return self

    def set(self, key, value, ex):
        self.data[key], self.ttl = value, ex

    async def exec(self):
        pass


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(job_cache, "redis_client", fake)
    return fake


@pytest.fixture
def model(monkeypatch):
    """The real analyzer with a fake model; returns the text it was sent."""
    sent = []

    async def complete(user_content, **kwargs):
        jobs = json.loads(user_content)
        sent.extend(job["description"] for job in jobs)
        return json.dumps({"jobs": [{
            "index": job["index"], "required_skills": [s for s in ("Python", "Kafka") if s in job["description"]],
            "preferred_skills": [], "seniority_level": None, "min_experience_years": None, "employment_type": None,
            "key_responsibilities": [],
        } for job in jobs]})

    monkeypatch.setattr(job_analyzer, "get_structured_completion", complete)
    return sent


def _job(description=ASKS_PYTHON, id="1", **more):
    return {"id": id, "source": "company", "title": "Backend Engineer", "company": "Acme", "location": "Chennai",
            "redirect_url": f"https://acme.example/{id}", "description": description, **more}


async def _search(*listings):
    state = {"raw_listings": list(listings), "preferences": {}, "candidate_profile": {}}
    return (await jd_analysis.jd_analysis_node(state))["analyzed_jobs"]


async def test_an_edited_posting_is_read_again_under_the_same_id(redis, model):
    assert (await _search(_job()))[0]["required_skills"] == ["Python"]
    assert (await _search(_job()))[0]["required_skills"] == ["Python"]
    assert len(model) == 1
    edited = await _search(_job(ASKS_PYTHON + " We need Kafka."))
    assert edited[0]["required_skills"] == ["Python", "Kafka"] and len(model) == 2


async def test_spacing_is_not_an_edit_but_the_title_is(redis, model):
    await _search(_job())
    await _search(_job("  We need Python. \n\n You will  build APIs.\n"))
    assert len(model) == 1
    await _search(_job(title="Senior Backend Engineer"))
    assert len(model) == 2


@pytest.mark.parametrize("what, new", [
    ("ANALYSIS_MODEL", "another-model"), ("BATCH_SYSTEM_PROMPT", "New prompt"), ("BATCH_SCHEMA", {"type": "object"}),
    ("ANALYSIS_DESCRIPTION_CHARS", 5000),
])
def test_a_change_to_how_postings_are_read_stops_using_old_analyses(monkeypatch, what, new):
    before = job_cache.analysis_key(_job())
    monkeypatch.setattr(job_analyzer, what, new)
    assert job_cache.analysis_key(_job()) != before


async def test_one_posting_in_two_cities_is_read_once(redis, model):
    chennai, pune = _job(id="1", salary_min=5), _job(id="2", location="Pune", salary_min=9)
    jobs = await _search(chennai, pune)
    assert len(model) == 1 and len(redis.data) == 1
    assert [(j["id"], j["location"], j["salary_min"], j["redirect_url"][-1], j["required_skills"]) for j in jobs] == [
        ("1", "Chennai", 5, "1", ["Python"]), ("2", "Pune", 9, "2", ["Python"])]
    again = await _search(pune, chennai)  # both from the one saved analysis
    assert [(j["id"], j["location"]) for j in again] == [("2", "Pune"), ("1", "Chennai")] and len(model) == 1


async def test_only_the_analysis_is_kept_with_when_and_by_what(redis, model):
    await _search(_job())
    entry = json.loads(next(iter(redis.data.values())))
    assert entry["model_asked"] == job_analyzer.ANALYSIS_MODEL and entry["analyzed_at"]
    assert entry["analysis"]["required_skills"] == ["Python"] and entry["analysis"]["analysis_method"] == "llm"
    assert not {"id", "location", "posted_at", "posting_skills", "description"} & set(entry["analysis"])
    assert redis.ttl == 14 * 24 * 3600


async def test_an_analysis_by_rules_is_not_kept(redis, monkeypatch):
    async def down(**kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr(job_analyzer, "get_structured_completion", down)
    jobs = await _search(_job(id="1"), _job(id="2"))
    assert [(j["id"], j["analysis_method"]) for j in jobs] == [("1", "rules"), ("2", "rules")]
    assert redis.data == {}


async def test_a_damaged_entry_is_a_miss(redis, model):
    redis.data[job_cache.analysis_key(_job())] = "not json"
    assert (await _search(_job()))[0]["required_skills"] == ["Python"] and len(model) == 1
