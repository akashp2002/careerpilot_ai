import json

import pytest

from app.core import job_analyzer


def _raw(i, **overrides):
    job = {
        "id": f"adzuna-{i}", "source": "adzuna", "title": f"Job {i}", "company": "Acme",
        "location": "Pune", "description": "Python role", "redirect_url": "https://x",
        "salary_min": None, "salary_max": None, "salary_currency": "INR",
    }
    job.update(overrides)
    return job


def _analysis(i, **overrides):
    analysis = {
        "index": i, "required_skills": ["Python"], "preferred_skills": [],
        "seniority_level": "mid", "min_experience_years": 2,
        "employment_type": "full-time", "key_responsibilities": [],
    }
    analysis.update(overrides)
    return analysis


def _respond_with(monkeypatch, payloads):
    calls = []
    payloads = list(payloads)

    async def fake_completion(**kwargs):
        calls.append(kwargs)
        return payloads.pop(0)

    monkeypatch.setattr(job_analyzer, "get_structured_completion", fake_completion)
    return calls


async def test_requests_strict_schema_and_maps_fields(monkeypatch):
    calls = _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0), _analysis(1)]})])

    jobs = await job_analyzer.analyze_job_batch([_raw(0, salary_min=512345.67), _raw(1)])

    assert calls[0]["json_schema"] is job_analyzer.BATCH_SCHEMA
    assert [j.id for j in jobs] == ["adzuna-0", "adzuna-1"]
    assert jobs[0].salary_min == 512345.67  # decimals no longer fail validation
    assert jobs[0].salary_currency == "INR"
    assert jobs[0].description_length == len("Python role")


async def test_missing_listing_fields_do_not_drop_the_batch(monkeypatch):
    _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0), _analysis(1)]})])

    jobs = await job_analyzer.analyze_job_batch([_raw(0, company=None, description=None), _raw(1)])

    assert [j.company for j in jobs] == ["", "Acme"]
    assert jobs[0].description_length == 0


async def test_one_invalid_analysis_only_drops_that_job(monkeypatch):
    bad = _analysis(1, min_experience_years="lots")
    _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0), bad, _analysis(2)]})])

    jobs = await job_analyzer.analyze_job_batch([_raw(0), _raw(1), _raw(2)])

    assert [j.id for j in jobs] == ["adzuna-0", "adzuna-2"]


async def test_bad_and_duplicate_indexes_are_ignored(monkeypatch):
    analyses = [_analysis(0), _analysis(0), _analysis(7), {"index": "x"}]
    _respond_with(monkeypatch, [json.dumps({"jobs": analyses})])

    jobs = await job_analyzer.analyze_job_batch([_raw(0)])

    assert [j.id for j in jobs] == ["adzuna-0"]


@pytest.mark.parametrize("given, expected", [("Senior", "senior"), ("intern", "entry"), (None, None)])
async def test_seniority_is_normalized(monkeypatch, given, expected):
    _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0, seniority_level=given)]})])
    jobs = await job_analyzer.analyze_job_batch([_raw(0)])
    assert jobs[0].seniority_level == expected


async def test_unparseable_output_is_retried(monkeypatch):
    calls = _respond_with(monkeypatch, ["not json", json.dumps([_analysis(0)])])

    jobs = await job_analyzer.analyze_job_batch([_raw(0)])

    assert len(calls) == 2
    assert [j.id for j in jobs] == ["adzuna-0"]


def test_seniority_synonyms_are_mapped_and_unknown_dropped():
    from app.core.job_analyzer import _build_job

    raw = {"id": "remoteok-1", "title": "Staff Engineer", "company": "c", "location": "Remote",
           "description": "d", "url": "u", "source": "remoteok"}
    base = {"index": 0, "required_skills": [], "preferred_skills": [], "min_experience_years": None,
            "employment_type": None, "key_responsibilities": [], "remote_type": None}

    assert _build_job(raw, {**base, "seniority_level": "Staff"}).seniority_level == "lead"
    assert _build_job(raw, {**base, "seniority_level": "Junior"}).seniority_level == "entry"
    assert _build_job(raw, {**base, "seniority_level": "senior"}).seniority_level == "senior"
    assert _build_job(raw, {**base, "seniority_level": "galactic"}).seniority_level is None
