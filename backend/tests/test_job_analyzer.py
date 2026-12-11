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


async def test_one_invalid_analysis_falls_back_to_rules_for_that_job(monkeypatch):
    bad = _analysis(1, min_experience_years="lots")
    _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0), bad, _analysis(2)]})])

    jobs = await job_analyzer.analyze_job_batch([_raw(0), _raw(1), _raw(2)])

    assert [j.id for j in jobs] == ["adzuna-0", "adzuna-1", "adzuna-2"]
    assert [j.analysis_method for j in jobs] == ["llm", "rules", "llm"]
    assert jobs[1].required_skills == ["Python"]  # found in "Python role" by the taxonomy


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

    raw = {"id": "remoteok-1", "title": "Platform Engineer", "company": "c", "location": "Remote",
           "description": "d", "url": "u", "source": "remoteok"}
    base = {"index": 0, "required_skills": [], "preferred_skills": [], "min_experience_years": None,
            "employment_type": None, "key_responsibilities": [], "remote_type": None}

    assert _build_job(raw, {**base, "seniority_level": "Staff"}).seniority_level == "lead"
    assert _build_job(raw, {**base, "seniority_level": "Junior"}).seniority_level == "entry"
    assert _build_job(raw, {**base, "seniority_level": "senior"}).seniority_level == "senior"
    assert _build_job(raw, {**base, "seniority_level": "galactic"}).seniority_level is None


async def test_skipped_jobs_are_asked_about_again(monkeypatch):
    calls = _respond_with(monkeypatch, [
        json.dumps({"jobs": [_analysis(0)]}),
        json.dumps({"jobs": [_analysis(0, required_skills=["Go"])]}),
    ])
    jobs = await job_analyzer.analyze_job_batch([_raw(0), _raw(1, description="Go services")])
    assert len(calls) == 2
    assert json.loads(calls[1]["user_content"])[0]["description"] == "Go services"
    assert [(j.id, j.analysis_method, j.required_skills) for j in jobs] == [
        ("adzuna-0", "llm", ["Python"]), ("adzuna-1", "llm", ["Go"])]


async def test_a_batch_the_model_never_answers_gets_rules_analyses(monkeypatch):
    _respond_with(monkeypatch, ["nope", "nope", "nope"])
    jobs = await job_analyzer.analyze_job_batch([
        _raw(0, title="Senior Data Engineer", description="Spark and Airflow. 5+ years of experience. Full-time."),
    ])
    job = jobs[0]
    assert job.analysis_method == "rules"
    assert job.required_skills == ["Airflow"]  # bare "Spark" is too ambiguous to find in prose
    assert (job.min_experience_years, job.seniority_level, job.employment_type) == (5, "senior", "full-time")


async def test_model_input_has_the_title(monkeypatch):
    calls = _respond_with(monkeypatch, [json.dumps({"jobs": [_analysis(0)]})])
    await job_analyzer.analyze_job_batch([_raw(0, title="Backend Engineer")])
    assert json.loads(calls[0]["user_content"])[0]["title"] == "Backend Engineer"


def _built(description, title="Engineer", **analysis):
    from app.core.job_analyzer import _build_job
    return _build_job(_raw(0, title=title, description=description), _analysis(0, **analysis))


def test_skills_are_cleaned_and_grounded():
    job = _built(
        "We use ReactJS, Node.js and PostgreSQL. Strong communication. Kubernetes is a plus.",
        required_skills=["reactjs", "Node.js", "communication", "Snowflake", "PostgreSQL", "React"],
        preferred_skills=["Kubernetes", "PostgreSQL"],
    )
    assert job.required_skills == ["React", "Node.js", "PostgreSQL"]  # normalized, deduped, no soft or unmentioned skill
    assert job.preferred_skills == ["Kubernetes"]                      # never in both lists


def test_alternatives_keep_only_the_mentioned_ones():
    job = _built("Django or Flask experience", required_skills=["Django or Flask or Rails"])
    assert job.required_skills == ["Django or Flask"]


def test_stated_experience_wins_and_guesses_are_dropped():
    assert _built("Requires 3-5 years of experience", min_experience_years=7).min_experience_years == 3
    assert _built("Requires 3-5 years of experience").max_experience_years == 5
    assert _built("Build APIs", min_experience_years=3).min_experience_years is None
    assert _built("Summer internship", min_experience_years=0).min_experience_years == 0


def test_title_sets_seniority_and_employment_type():
    job = _built("Python work", title="Backend Engineering Intern", seniority_level="senior", employment_type="full time")
    assert (job.seniority_level, job.employment_type) == ("entry", "internship")
    job = _built("Python work. 6+ years experience", seniority_level=None, employment_type="Full Time")
    assert (job.seniority_level, job.employment_type) == ("senior", "full-time")


def test_excerpt_prefers_requirements_and_keeps_the_experience_line():
    from app.core.job_analyzer import analysis_excerpt
    text = "\n".join([
        "About Acme", "Acme builds rockets. " * 60,
        "Responsibilities", "Build services. " * 20,
        "Requirements", "Python, Kafka. Minimum 4 years of experience in backend roles.",
        "Benefits", "Free lunch. " * 50,
    ])
    excerpt = analysis_excerpt(text, 600)
    assert "Python, Kafka" in excerpt and "Responsibilities" in excerpt
    assert "rockets" not in excerpt and "lunch" not in excerpt
    assert excerpt.index("Responsibilities") < excerpt.index("Requirements")  # original order

    long_story = "About us\n" + "We grew 4 years in a row. " * 10 + "\n" + "Story. " * 400 + "\nHiring note: 2+ years of experience with Go"
    assert "2+ years of experience with Go" in analysis_excerpt(long_story, 500)
