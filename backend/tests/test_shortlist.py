"""Choosing which listings are read when a search finds more than fit."""

import pytest

from app.agents import jd_analysis
from app.core import shortlist as sl

PROFILE = {"skills": ["Python", "Django"], "experience": [], "projects": []}


def _job(i, source="adzuna", **extra):
    return {"id": f"{source}-{i}", "source": source, "title": f"Backend Engineer {i}", "company": f"C{i}",
            "location": "Pune", "description": "", **extra}


def _best_is_highest_number(profile, jobs, preferences):
    return sorted(jobs, key=lambda j: -int(j["title"].split()[-1]))


@pytest.fixture
def ranker(monkeypatch):
    monkeypatch.setattr(sl, "score_jobs", _best_is_highest_number)


@pytest.fixture
def node(monkeypatch, ranker):
    """The analysis node with a fake model and cache; returns what was sent to the model."""
    sent, cached = [], {}

    async def get(jobs):
        return {(j["id"], j["source"]): cached[j["id"]] for j in jobs if j["id"] in cached}

    async def analyze(batch):
        sent.extend(j["id"] for j in batch)
        return [type("A", (), {"model_dump": lambda self, j=j: {**j}})() for j in batch]

    async def save(jobs):
        pass

    monkeypatch.setattr(jd_analysis, "get_cached_analyses", get)
    monkeypatch.setattr(jd_analysis, "analyze_job_batch", analyze)
    monkeypatch.setattr(jd_analysis, "save_to_cache", save)
    return sent, cached


def test_the_best_jobs_are_read_whatever_order_they_came_in(ranker):
    read, left = sl.shortlist(PROFILE, [_job(i) for i in range(10)], {}, 4)
    assert [j["id"] for j in read] == ["adzuna-9", "adzuna-8", "adzuna-7", "adzuna-6"]
    assert [j["id"] for j in left] == [f"adzuna-{i}" for i in (5, 4, 3, 2, 1, 0)]


def test_each_source_keeps_a_few_places(ranker):
    jobs = [_job(i) for i in range(5)] + [_job(i, "company") for i in range(100, 120)]
    read, left = sl.shortlist(PROFILE, jobs, {}, 10)
    assert [j["id"] for j in read if j["source"] == "adzuna"] == ["adzuna-4", "adzuna-3", "adzuna-2"]
    assert len(read) == 10 and len(left) == 15


def test_a_small_search_is_read_whole_without_scoring(monkeypatch):
    monkeypatch.setattr(sl, "score_jobs", lambda *a: pytest.fail("nothing to choose"))
    jobs = [_job(i) for i in range(3)]
    assert sl.shortlist(PROFILE, jobs, {}, 25) == (jobs, [])


def test_jobs_the_ranker_leaves_out_come_last(monkeypatch):
    monkeypatch.setattr(sl, "score_jobs", lambda p, jobs, prefs: [j for j in jobs if j["title"] != "Backend Engineer 0"])
    ordered = sl.quick_order(PROFILE, [_job(0), _job(1), _job(2)], {})
    assert [j["id"] for j in ordered] == ["adzuna-1", "adzuna-2", "adzuna-0"]


def test_a_failed_order_still_reads_jobs(monkeypatch):
    def broken(*args):
        raise RuntimeError("model failed")

    monkeypatch.setattr(sl, "score_jobs", broken)
    read, left = sl.shortlist(PROFILE, [_job(i) for i in range(5)], {}, 3)
    assert [j["id"] for j in read] == ["adzuna-0", "adzuna-1", "adzuna-2"] and len(left) == 2


async def test_unread_jobs_wait_and_compete_in_the_next_round(node):
    sent, _ = node
    first = await jd_analysis.jd_analysis_node({"raw_listings": [_job(i) for i in range(30)], "search_round": 0})
    assert len(sent) == 25
    assert [j["id"] for j in first["pending_listings"]] == [f"adzuna-{i}" for i in (4, 3, 2, 1, 0)]
    assert first["search_log"] == [{"step": "read", "round": 0, "found": 30, "read": 25, "waiting": 5}]

    sent.clear()
    # 13 weaker new jobs: the best of those waiting are read before them
    new = [_job(i, title=f"Backend Engineer {i - 200}") for i in range(100, 113)]
    second = await jd_analysis.jd_analysis_node(
        {"raw_listings": new, "pending_listings": first["pending_listings"], "search_round": 1})
    assert len(sent) == 15 and {f"adzuna-{i}" for i in range(5)} <= set(sent)
    assert len(second["pending_listings"]) == 3


async def test_cached_jobs_beyond_the_limit_are_added_without_a_model_call(node):
    sent, cached = node
    cached.update({f"adzuna-{i}": {"required_skills": ["Python"]} for i in range(20)})
    result = await jd_analysis.jd_analysis_node({"raw_listings": [_job(i) for i in range(50)], "search_round": 0})
    # 25 chosen (none cached), plus the best 15 of the 20 cached ones
    assert len(sent) == 25 and not set(sent) & set(cached)
    assert len(result["analyzed_jobs"]) == 25 + jd_analysis.MAX_EXTRA_CACHED
    assert len(result["pending_listings"]) == 10


async def test_a_search_that_fits_says_nothing_about_choosing(node):
    result = await jd_analysis.jd_analysis_node({"raw_listings": [_job(i) for i in range(4)], "search_round": 0})
    assert result["pending_listings"] == [] and "search_log" not in result
