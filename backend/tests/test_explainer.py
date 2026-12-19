"""Grounded explanations: quotes are checked against the resume, unsupported
claims are dropped, and results stream and cache. The model is faked."""

import asyncio
import json

import pytest

from app.core import explainer, explanation_runs
from app.core.explainer import (Verifier, find_quote, match_requirement, parse_line, quote_shows_requirement,
                                take_objects)

PROFILE = {
    "skills": ["Python", "Django", "PostgreSQL", "Docker"],
    "experience": [{
        "title": "Backend Engineer", "company": "Fintech",
        "bullets": ["Built payment APIs in Python and Django serving 2M requests a day",
                    "Cut p95 latency by 40% with Redis caching and query tuning on PostgreSQL"],
    }],
    "projects": [{"name": "Chat app", "description": "Realtime chat with WebSockets and FastAPI", "bullets": []}],
    "education": [],
}
JOB = {
    "id": "j1", "source": "company", "title": "Backend Engineer", "company": "Acme",
    "required_skills": ["Python", "PostgreSQL", "Kafka", "Docker"],
    "preferred_skills": ["Redis"],
    "key_responsibilities": ["Design and build payment APIs"],
    "match_tier": "good",
    "score_breakdown": {"matched_skills": ["Python", "PostgreSQL", "Docker"], "missing_skills": ["Kafka"]},
}
EVIDENCE = explainer.resume_evidence(PROFILE)


def _line(**item):
    return json.dumps(item)


# ── Single checks ─────────────────────────────────────────────────────────────

def test_parse_line_accepts_schema_items_only():
    assert parse_line(_line(type="gap", requirement="Kafka", how_to_close="Build a consumer")).requirement == "Kafka"
    assert parse_line('```json') is None
    assert parse_line(_line(type="strength", requirement="Python")) is None  # no quote
    assert parse_line(_line(type="opinion", text="hi")) is None
    assert parse_line("{not json") is None


def test_objects_are_found_by_braces_not_newlines():
    a = _line(type="gap", requirement="Kafka", how_to_close='Use {braces} and "quotes" in text')
    b = _line(type="verdict", text="ok")
    objects, rest = take_objects(f"```json\n{a}{b} prose {{\"type\": \"verd")
    assert objects == [a, b]
    assert rest == '{"type": "verd'  # still being written
    assert take_objects("just prose")[1] == ""


def test_quotes_must_be_in_the_resume():
    assert find_quote("Built payment APIs in Python and Django", EVIDENCE)[:2] == (
        "Built payment APIs in Python and Django", "Backend Engineer at Fintech")
    # Different punctuation and spacing: the resume's own words are shown
    quote, where, line = find_quote("Cut p95 latency by 40%  with Redis caching, and query tuning", EVIDENCE)
    assert quote == "Cut p95 latency by 40% with Redis caching and query tuning" and where.startswith("Backend")
    assert line == "Cut p95 latency by 40% with Redis caching and query tuning on PostgreSQL"
    assert find_quote("Realtime chat with WebSockets", EVIDENCE)[1] == "Project: Chat app"
    # Reworded, invented, or stitched from two lines
    assert find_quote("Built payment APIs in Go and Kafka", EVIDENCE) is None
    assert find_quote("Led a team of 12 engineers", EVIDENCE) is None
    assert find_quote("Django serving 2M requests a day Cut p95 latency", EVIDENCE) is None
    assert find_quote("Python", EVIDENCE) is None  # too short to show anything


def test_requirements_must_be_the_jobs_own():
    requirements = explainer.job_requirements(JOB)
    assert match_requirement("postgresql", requirements) == "PostgreSQL"
    assert match_requirement("design and build the payment APIs", requirements) == "Design and build payment APIs"
    assert match_requirement("Kubernetes", requirements) is None
    assert match_requirement("Kafka (required)", requirements) == "Kafka"  # label copied from the prompt
    assert match_requirement("payment APIs", requirements) is None  # part of a requirement isn't the requirement


def test_a_named_skill_must_be_in_its_quote():
    assert quote_shows_requirement("PostgreSQL", "query tuning on PostgreSQL")
    assert quote_shows_requirement("Postgres", "query tuning on PostgreSQL")  # alias
    assert not quote_shows_requirement("Docker", "Built payment APIs in Python and Django")
    assert quote_shows_requirement("Django or Flask", "APIs in Python and Django")
    assert quote_shows_requirement("Design and build payment APIs", "Built payment APIs")  # not a named skill


# ── The verifier over a whole reply ───────────────────────────────────────────

def _verify(*items, job=JOB, profile=PROFILE):
    verifier = Verifier(job, profile)
    events = [verifier.check(parse_line(_line(**item))) for item in items]
    return verifier, events


async def test_verifier_keeps_backed_claims_and_drops_the_rest():
    verifier, events = _verify(
        {"type": "strength", "requirement": "Python", "resume_quote": "Built payment APIs in Python and Django"},
        {"type": "strength", "requirement": "Docker", "resume_quote": "Built payment APIs in Python and Django"},
        {"type": "strength", "requirement": "Kubernetes", "resume_quote": "Realtime chat with WebSockets"},
        {"type": "strength", "requirement": "Redis", "resume_quote": "Ran Redis clusters for 5 years"},
        {"type": "strength", "requirement": "Python", "resume_quote": "Realtime chat with WebSockets and FastAPI"},
        {"type": "gap", "requirement": "Kafka", "how_to_close": "Add a Kafka consumer to the chat project"},
        {"type": "gap", "requirement": "Docker", "how_to_close": "Learn Docker"},
        {"type": "verdict", "text": "A good fit: your Python payments work matches, Kafka is the gap."},
    )
    assert [e and e["type"] for e in events] == ["strength", None, None, None, None, "gap", "weak", None]
    assert (await verifier.finish())[-1]["type"] == "verdict"
    reasons = [d["reason"] for d in verifier.dropped]
    assert reasons == ["quote doesn't mention the skill", "not a requirement of this job",
                       "quote not found in the resume", "requirement already covered"]
    result = verifier.result()
    assert result.strengths[0].source == "Backend Engineer at Fintech"
    assert result.strengths[0].evidence == "strong"  # at work, serving 2M requests a day
    assert [g.requirement for g in result.gaps] == ["Kafka"]
    # Docker is in the skills list, and nothing else on the resume shows it
    assert [(w.requirement, w.resume_quote, w.how_to_close) for w in result.weak] == [("Docker", None, "Learn Docker")]


async def test_a_verdict_naming_skills_from_nowhere_is_replaced():
    verifier, events = _verify(
        {"type": "strength", "requirement": "Python", "resume_quote": "Built payment APIs in Python and Django"},
        {"type": "verdict", "text": "Great fit thanks to your Kubernetes and Terraform experience."},
    )
    assert (await verifier.finish())[-1]["text"] == \
        "Good match: 1 requirement backed by your resume, 1 with only weak evidence."
    assert verifier.dropped[0]["reason"] == "names a skill in neither the resume nor the job"


# ── How much a quote proves ───────────────────────────────────────────────────

LEARNER = {
    "skills": ["Python", "Kubernetes", "Docker", "Terraform"], "education": [],
    "experience": [{"title": "Intern", "company": "Acme", "bullets": [
        "Completed an introductory Kubernetes workshop", "Wrote Python scripts for the support team",
        "Shadowed senior engineers during production incident calls"]}],
    "projects": [{"name": "Notes", "description": "Notes app built with Docker while following a tutorial",
                  "technologies": ["Docker"]}],
}
OPS_JOB = {"title": "Platform Engineer", "company": "X", "required_skills": ["Kubernetes", "Docker", "Terraform", "Python"],
           "key_responsibilities": ["Operate production clusters"], "match_tier": "stretch",
           "score_breakdown": {"matched_skills": ["Kubernetes", "Docker", "Terraform", "Python"]}}


def _checker(monkeypatch, *grades, error=None):
    asked = []

    async def grade(pairs):
        asked.append(pairs)
        if error:
            raise error
        return list(grades)

    monkeypatch.setattr(explainer.ev, "grade_with_model", grade)
    return asked


async def test_a_workshop_is_weak_evidence_and_can_be_a_gap(monkeypatch):
    asked = _checker(monkeypatch)
    quote = {"type": "strength", "requirement": "Kubernetes", "resume_quote": "Completed an introductory Kubernetes workshop"}
    _, events = _verify(quote, job=OPS_JOB, profile=LEARNER)
    assert events[0]["type"] == "weak" and events[0]["source"] == "Intern at Acme"
    # The word is on the resume, which used to be enough to throw the gap away
    verifier, events = _verify({"type": "gap", "requirement": "Kubernetes", "how_to_close": "Run a small cluster"},
                               job=OPS_JOB, profile=LEARNER)
    assert events[0]["type"] == "weak" and events[0]["how_to_close"] == "Run a small cluster"
    closing = await verifier.finish()
    assert [e.get("requirement") for e in closing] == ["Terraform", None]  # listed only; Docker has a project
    assert asked == []  # the rules settled it all


async def test_duties_and_unclear_lines_are_asked_about_together(monkeypatch):
    asked = _checker(monkeypatch, "none", "weak")
    verifier, events = _verify(
        {"type": "strength", "requirement": "Operate production clusters",
         "resume_quote": "Shadowed senior engineers during production incident calls"},
        {"type": "strength", "requirement": "Docker", "resume_quote": "Notes app built with Docker"},
        {"type": "strength", "requirement": "Python", "resume_quote": "Wrote Python scripts for the support team"},
        {"type": "verdict", "text": "You know Docker well, and Python."}, job=OPS_JOB, profile=LEARNER)
    assert [e and e["type"] for e in events] == [None, None, "strength", None]
    closing = await verifier.finish()
    assert len(asked) == 1 and [p[0] for p in asked[0]] == ["Operate production clusters", "Docker"]
    assert asked[0][1][2].endswith("while following a tutorial")  # the whole line, not only the part quoted
    assert [(e["type"], e.get("requirement")) for e in closing] == [("weak", "Docker"), ("weak", "Terraform"), ("verdict", None)]
    assert [d["reason"] for d in verifier.dropped] == ["the quote doesn't show this", "praises a skill with only weak evidence"]
    assert closing[-1]["text"] == "Stretch: 1 requirement backed by your resume, 2 with only weak evidence."


async def test_when_the_check_fails_nothing_unproven_is_shown_as_a_strength(monkeypatch):
    _checker(monkeypatch, error=RuntimeError("model down"))
    verifier, _ = _verify(
        {"type": "strength", "requirement": "Operate production clusters",
         "resume_quote": "Shadowed senior engineers during production incident calls"},
        {"type": "strength", "requirement": "Docker", "resume_quote": "Notes app built with Docker"},
        job=OPS_JOB, profile=LEARNER)
    await verifier.finish()
    assert verifier.unchecked and verifier.strengths == []
    assert [w.requirement for w in verifier.weak] == ["Docker", "Terraform"]


def test_a_better_line_on_the_resume_replaces_a_weak_quote():
    profile = {**LEARNER, "experience": [{"title": "Intern", "company": "Acme", "bullets": [
        "Completed an introductory Kubernetes workshop", "Deployed the search service to Kubernetes"]}]}
    _, events = _verify({"type": "strength", "requirement": "Kubernetes",
                         "resume_quote": "Completed an introductory Kubernetes workshop"}, job=OPS_JOB, profile=profile)
    assert (events[0]["type"], events[0]["resume_quote"], events[0]["evidence"]) == (
        "strength", "Deployed the search service to Kubernetes", "moderate")


@pytest.mark.parametrize("text, praised", [
    ("You have strong skills in Python and Docker.", True),
    ("Your Python work fits, but you need more Docker experience.", False),
    ("Docker is the main gap; your Python work fits.", False),
    ("Your Python work fits the role.", False),
])
def test_a_verdict_may_name_a_weak_skill_only_as_one(text, praised):
    assert explainer.praises_weak_skill(text, ["Docker"]) is praised


def test_the_prompt_marks_lines_that_only_show_learning():
    prompt = explainer.build_prompt(OPS_JOB, LEARNER, "stretch")
    assert "[Intern at Acme | learning or helping only] Completed an introductory" in prompt
    assert "[Intern at Acme] Wrote Python scripts" in prompt
    assert "[Project: Notes | involves learning or helping] Notes app built with Docker" in prompt


def test_prompt_contains_only_quotable_lines_and_requirements():
    prompt = explainer.build_prompt(JOB, PROFILE, "good")
    assert "[Backend Engineer at Fintech] Built payment APIs" in prompt
    assert "- Kafka (required)" in prompt and "- Redis (nice to have)" in prompt
    assert "Good match" in prompt


# ── Streaming ─────────────────────────────────────────────────────────────────

REPLY = "\n".join([
    _line(type="strength", requirement="Python", resume_quote="Built payment APIs in Python and Django"),
    _line(type="strength", requirement="Kafka", resume_quote="Used Kafka for event streaming"),
    "some stray prose",
    _line(type="gap", requirement="Kafka", how_to_close="Add a Kafka consumer to the chat project"),
    _line(type="verdict", text="A good fit for the payments work; Kafka is the one gap."),
])


def _fake_model(reply=REPLY, calls=None, delay=0.0):
    async def stream(system, user, model, **kwargs):
        if calls is not None:
            calls.append(model)
        for i in range(0, len(reply), 7):  # chunks split lines anywhere
            if delay:
                await asyncio.sleep(delay)
            yield reply[i:i + 7]
    return stream


async def _collect(agen):
    return [event async for event in agen]


async def test_stream_emits_verified_items_as_lines_complete(monkeypatch):
    monkeypatch.setattr(explainer, "stream_completion", _fake_model())
    events = await _collect(explainer.explain_stream(JOB, PROFILE))

    assert [e["type"] for e in events] == ["strength", "gap", "weak", "verdict", "complete"]
    complete = events[-1]
    assert complete["dropped"] == 1  # the invented Kafka quote; prose isn't a claim
    assert set(complete["explanation"]) == {"verdict", "strengths", "weak", "gaps"}


async def test_objects_on_one_line_still_stream(monkeypatch):
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(REPLY.replace("\n", "")))
    events = await _collect(explainer.explain_stream(JOB, PROFILE))
    assert [e["type"] for e in events] == ["strength", "gap", "weak", "verdict", "complete"]


async def test_a_reply_without_a_verdict_gets_one_from_the_tier(monkeypatch):
    reply = _line(type="gap", requirement="Kafka", how_to_close="Build a small Kafka pipeline")
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(reply))
    events = await _collect(explainer.explain_stream(JOB, PROFILE))
    assert events[-2] == {"type": "verdict", "text": "Good match: 0 requirements backed by your resume, 1 with only weak evidence, 1 gap to close."}


@pytest.fixture
def runs(monkeypatch):
    monkeypatch.setattr(explanation_runs.job_cache, "redis_client", None)
    explanation_runs._memory_cache.clear()
    return explanation_runs.ExplanationRuns()


async def test_runs_are_cached_by_job_and_resume_version(monkeypatch, runs):
    calls = []
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(calls=calls))

    first = await _collect(runs.stream(JOB, PROFILE))
    again = await _collect(runs.stream(JOB, PROFILE))
    assert len(calls) == 1
    assert first[-1]["cached"] is False and again[-1]["cached"] is True
    strip = lambda events: [e for e in events if e["type"] != "status"]  # noqa: E731
    assert sorted(e["type"] for e in strip(first)) == sorted(e["type"] for e in again)

    edited = {**PROFILE, "skills": [*PROFILE["skills"], "Kafka"]}
    await _collect(runs.stream(JOB, edited))
    assert len(calls) == 2  # a changed resume is a new explanation


async def test_an_explanation_that_could_not_be_checked_is_not_kept(monkeypatch, runs):
    calls = []
    _checker(monkeypatch, error=RuntimeError("model down"))
    duty = _line(type="strength", requirement="Design and build payment APIs", resume_quote="Built payment APIs in Python")
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(duty, calls=calls))
    first = await _collect(runs.stream(JOB, PROFILE))
    assert first[-1]["explanation"]["strengths"] == []
    await _collect(runs.stream(JOB, PROFILE))
    assert len(calls) == 2


async def test_viewers_of_the_same_job_share_one_model_call(monkeypatch, runs):
    calls = []
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(calls=calls, delay=0.001))
    a, b = await asyncio.gather(_collect(runs.stream(JOB, PROFILE)), _collect(runs.stream(JOB, PROFILE)))
    assert len(calls) == 1
    assert a[-1]["type"] == b[-1]["type"] == "complete"


async def test_a_failed_run_reports_an_error_and_is_not_cached(monkeypatch, runs):
    async def broken(*args, **kwargs):
        raise RuntimeError("model down")
        yield  # pragma: no cover

    monkeypatch.setattr(explainer, "stream_completion", broken)
    events = await _collect(runs.stream(JOB, PROFILE))
    assert events[-1]["type"] == "error"
    assert explanation_runs._memory_cache == {}


DUTY = _line(type="strength", requirement="Design and build payment APIs", resume_quote="Built payment APIs in Python")


async def _never(*args, **kwargs):
    await asyncio.Event().wait()


async def test_a_check_that_never_answers_still_ends_the_card(monkeypatch, runs):
    monkeypatch.setattr(explainer.ev, "CHECK_SECONDS", 0.02)
    monkeypatch.setattr(explainer.ev, "get_structured_completion", _never)
    monkeypatch.setattr(explainer, "stream_completion", _fake_model("\n".join([DUTY, REPLY])))
    async with asyncio.timeout(5):
        events = await _collect(runs.stream(JOB, PROFILE))
    assert {"type": "status", "message": "Double-checking 1 more point..."} in events
    complete = events[-1]
    assert complete["type"] == "complete" and complete["checked"] is False
    # What the rules confirmed stays; what nobody could check isn't called a strength
    assert [s["requirement"] for s in complete["explanation"]["strengths"]] == ["Python"]


async def test_a_model_that_stops_writing_ends_in_an_error_and_frees_its_place(monkeypatch):
    monkeypatch.setattr(explanation_runs.job_cache, "redis_client", None)
    explanation_runs._memory_cache.clear()
    runs = explanation_runs.ExplanationRuns(max_concurrent=1)

    async def stops(*args, **kwargs):
        yield REPLY[:REPLY.index("\n") + 1]
        await _never()

    monkeypatch.setattr(explainer, "WRITE_SECONDS", 0.02)
    monkeypatch.setattr(explainer, "stream_completion", stops)
    async with asyncio.timeout(5):
        events = await _collect(runs.stream(JOB, PROFILE))
        assert [e["type"] for e in events] == ["status", "strength", "error"]
        assert "too long" in events[-1]["message"]
        assert explanation_runs._memory_cache == {}

        monkeypatch.setattr(explainer, "WRITE_SECONDS", 5)
        monkeypatch.setattr(explainer, "stream_completion", _fake_model())
        assert (await _collect(runs.stream(JOB, PROFILE)))[-1]["type"] == "complete"


async def test_a_run_finishes_and_caches_after_the_viewer_leaves(monkeypatch, runs):
    monkeypatch.setattr(explainer, "stream_completion", _fake_model(delay=0.001))
    stream = runs.stream(JOB, PROFILE)
    await stream.__anext__()  # the viewer sees the first event, then closes the card
    await stream.aclose()
    await asyncio.gather(*runs._tasks)
    assert await explanation_runs.get_cached(explanation_runs.cache_key(JOB, PROFILE)) is not None
