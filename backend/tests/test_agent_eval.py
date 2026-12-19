"""The agent evaluation itself: its job market, its marks and its recorded AI."""

import json
from types import SimpleNamespace

import groq
import httpx
import pytest

from evals.agent import cloudflare, market, world
from evals.agent.play import Played, Step, load_candidates, load_scenarios
from evals.agent.scoring import broken, is_mistake, is_right, mark, summarize, understood
from evals.run_agent_eval import find_drops

POSTINGS = market.load()
CANDIDATES = load_candidates()
BACKEND = CANDIDATES["backend"]
WANTS = {"kinds": ["backend"], "places": ["Bangalore"]}


def _posting(title, company, board="company"):
    return next(p for p in POSTINGS.values() if (p.title, p.company, p.board) == (title, company, board))


# ── The market ────────────────────────────────────────────────────────────────

def test_a_posting_says_its_facts_in_words():
    posting = _posting("Backend Engineer", "Larkspur Labs")
    for fact in ("3-5 years", "Python", "Django or FastAPI", "PostgreSQL", "AWS"):
        assert fact in posting.text


def test_adzuna_postings_are_cut_and_some_lose_their_years():
    cut = [p for p in POSTINGS.values() if p.board == "adzuna"]
    assert all(len(p.shown) <= market.ADZUNA_TEXT_CHARS for p in cut)
    assert 5 < sum(p.min_years is not None and not p.says_years for p in cut) < len(cut) / 2


def test_every_scenario_can_be_marked():
    ids = [s["id"] for s in load_scenarios()]
    assert len(ids) == len(set(ids))
    for scenario in load_scenarios():
        candidate, wants = CANDIDATES[scenario["who"]], dict(scenario.get("wants") or {})
        for move in [scenario, *(scenario.get("then") or [])]:
            wants |= move.get("wants") or {}
            if move.get("expect") == "asks":
                continue
            right = sum(is_right(p, wants, candidate) for p in POSTINGS.values())
            assert (right == 0) == (move.get("expect") == "nothing"), scenario["id"]


# ── The marks ─────────────────────────────────────────────────────────────────

def test_what_breaks_a_must():
    fintech = _posting("Backend Engineer, Payments", "Coinbridge Pay")
    assert broken(fintech, WANTS) == []
    assert broken(fintech, {**WANTS, "not_industries": ["fintech"]}) == ["industry"]
    assert broken(fintech, {**WANTS, "not_companies": ["Coinbridge Pay Pvt Ltd"]}) == ["company"]
    assert broken(fintech, {**WANTS, "min_pay": 4_000_000}) == ["pay"]
    assert broken(fintech, {**WANTS, "places": ["Pune"]}) == ["place"]
    remote = _posting("Backend Engineer", "Driftnote")
    assert broken(remote, WANTS) == []  # nothing was said about remote work
    assert broken(remote, {**WANTS, "remote": False}) == ["remote"]
    assert broken(_posting("Backend Engineer", "Redwood Grid", "remoteok"), WANTS) == ["remote in another country"]
    assert broken(_posting("Backend Developer Intern", "Larkspur Labs"), {**WANTS, "internships": False}) == ["internship"]
    assert broken(_posting("Backend Engineer", "Old Banyan Media"), WANTS) == ["too old"]


def test_which_jobs_are_right():
    right = lambda *which: is_right(_posting(*which), WANTS, BACKEND)  # noqa: E731
    assert right("Backend Engineer", "Larkspur Labs")
    assert not right("Senior Backend Engineer", "Blue Harbour Tech")     # 6+ years
    assert not right("Backend Engineer", "Tiffin Express", "adzuna")     # Java
    assert not right("Backend Developer Intern", "Larkspur Labs")        # wasn't asked for
    assert not right("Backend Support Engineer", "Nimbus Retail", "adzuna")


def test_a_wrong_good_match_is_a_mistake_only_if_its_text_shows_it():
    good = {"match_tier": "good"}
    senior = _posting("Staff Backend Engineer", "Blue Harbour Tech")
    assert is_mistake(senior, good, WANTS, BACKEND) == "too senior"
    assert is_mistake(senior, {"match_tier": "stretch"}, WANTS, BACKEND) is None
    assert is_mistake(_posting("Backend Support Engineer", "Nimbus Retail", "adzuna"), good, WANTS, BACKEND) == "another kind of job"
    hidden = next(p for p in POSTINGS.values() if p.kind == "backend" and p.min_years and not p.says_years)
    hidden = market.Posting(**{**{f: getattr(hidden, f) for f in hidden.__dataclass_fields__}, "min_years": 15})
    assert is_mistake(hidden, good, WANTS, BACKEND) != "too senior"


def test_settings_are_compared_with_what_was_meant():
    meant = {"places": ["Bangalore"], "remote": True, "min_pay": 1_500_000, "must_skills": ["Apache Spark"]}
    right = {"locations": ["Bengaluru"], "remote_ok": True, "salary_min": 1_500_000, "must_have_skills": ["Spark"]}
    assert understood(right, meant) == []
    assert understood({**right, "locations": ["Bangalore", "Pune"], "salary_min": 150_000}, meant) == ["places", "pay"]
    wants_python = {"locations": ["Pune"], "must_have_skills": ["Python", "Docker"]}
    assert understood(wants_python, {"places": ["Pune"]}, "Python jobs in Pune") == ["must-have skills"]
    assert understood({**wants_python, "must_have_skills": ["Python"]}, {"places": ["Pune"]}, "Python jobs in Pune") == []
    assert understood({"locations": ["Remote"], "remote_ok": True}, {"places": [], "remote": True}) == []


def _played(scenario, ranked, **more):
    log = [{"step": "reflect", "suggestions": more.pop("suggestions", [])}]
    step = Step(False, "", {"locations": ["Bangalore"]}, ranked, log, {j["id"] for j in ranked}, [ranked])
    return Played(scenario, [step], more.pop("calls", []), 100, 1.0, {}, [])


def test_a_scenario_needs_three_right_jobs_and_nothing_broken():
    scenario = {"id": "x", "group": "first search", "who": "backend", "say": "", "wants": WANTS}
    right = [{"id": p.id, "match_tier": "good"} for p in POSTINGS.values() if is_right(p, WANTS, BACKEND)]
    assert mark(_played(scenario, right[:3]), POSTINGS, CANDIDATES)["success"]
    assert not mark(_played(scenario, right[:2]), POSTINGS, CANDIDATES)["success"]
    elsewhere = {"id": _posting("Junior Backend Developer", "Monsoon Apps").id, "match_tier": "weak"}
    marked = mark(_played(scenario, [*right[:5], elsewhere]), POSTINGS, CANDIDATES)
    assert not marked["success"] and marked["breaks"] == 1 and "place" in marked["why"][0]


def test_nothing_to_find_must_be_said():
    scenario = {"id": "x", "group": "g", "who": "backend", "say": "", "expect": "nothing", "wants": {**WANTS, "min_pay": None}}
    assert not mark(_played(scenario, []), POSTINGS, CANDIDATES)["success"]
    assert mark(_played(scenario, [], suggestions=[{"text": "Add another city"}]), POSTINGS, CANDIDATES)["success"]


def test_calls_that_bring_nothing_new_are_wasted():
    scenario = {"id": "x", "group": "g", "who": "backend", "say": "", "wants": WANTS}
    calls = [{"asked": "a", "returned": ["1", "2"]}, {"asked": "b", "returned": ["2"]}, {"asked": "c", "returned": []},
             {"asked": "d", "returned": ["2", "3"]}]
    marked = mark(_played(scenario, [], calls=calls), POSTINGS, CANDIDATES)
    assert (marked["adzuna_calls"], marked["wasted_calls"]) == (4, 2)
    assert summarize([marked])["adzuna_calls_wasted"] == 0.5


def test_a_drop_is_found_and_a_rounding_difference_is_not():
    standard = {"task_success": 0.9, "constraints_kept": 1.0, "recovered_from_failures": 1.0}
    assert find_drops({"task_success": 0.88, "constraints_kept": 0.996, "recovered_from_failures": 1.0}, standard) == []
    assert len(find_drops({"task_success": 0.8, "constraints_kept": 0.9, "recovered_from_failures": 0.8}, standard)) == 3


# ── The recorded AI ───────────────────────────────────────────────────────────

REQUEST = {"model": "m", "tools": [{"function": {"name": "submit_plan"}}], "tool_choice": "required",
           "messages": [{"role": "system", "content": "Plan."}, {"role": "user", "content": "Python in Pune"}]}


@pytest.fixture
def ai(monkeypatch, tmp_path):
    """An AI with nothing recorded, and a "real" one that counts its calls."""
    monkeypatch.setattr(world, "RECORDINGS", tmp_path / "recordings.json")
    asked = []

    async def create(**request):
        asked.append(request)
        call = SimpleNamespace(id="c1", function=SimpleNamespace(name="submit_plan", arguments="{}"))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]))],
                               usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))

    def make(**options):
        made = world.AI(**options)
        made._groq = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        made.start("s")
        return made

    return SimpleNamespace(make=make, asked=asked, create=create)


async def test_a_reply_is_recorded_once_and_replayed(ai):
    first = ai.make(ask_ai=True)
    await first.groq.chat.completions.create(**REQUEST)
    first.save()
    again = ai.make(ask_ai=True)
    reply = await again.groq.chat.completions.create(**REQUEST)
    assert len(ai.asked) == 1 and again.lookups == {"exact": 1} and again.tokens == 15
    assert reply.choices[0].message.tool_calls[0].function.name == "submit_plan"


async def test_a_changed_prompt_is_noticed_and_asked_again_only_with_ai(ai):
    first = ai.make(ask_ai=True)
    await first.groq.chat.completions.create(**REQUEST)
    first.save()
    changed = {**REQUEST, "messages": [{"role": "system", "content": "Plan well."}, REQUEST["messages"][1]]}
    replay = ai.make()
    await replay.groq.chat.completions.create(**changed)
    assert replay.lookups == {"old_prompt": 1} and len(ai.asked) == 1
    asking = ai.make(ask_ai=True)
    await asking.groq.chat.completions.create(**changed)
    assert asking.lookups == {"asked": 1} and len(ai.asked) == 2


async def test_a_slightly_different_request_gets_the_reply_from_the_same_point(ai):
    first = ai.make(ask_ai=True)
    await first.groq.chat.completions.create(**REQUEST)
    first.save()
    other = {**REQUEST, "messages": [REQUEST["messages"][0], {"role": "user", "content": "Python in Pune, score 61.2"}]}
    replay = ai.make()
    await replay.groq.chat.completions.create(**other)
    assert replay.lookups == {"moved": 1}
    with pytest.raises(groq.RateLimitError):  # the second turn was never recorded: the app's fallbacks take over
        await replay.groq.chat.completions.create(**{**other, "messages": [*other["messages"], {"role": "user", "content": "x"}]})
    assert replay.lookups["missing"] == 1


async def test_the_daily_limit_stops_the_run_and_records_nothing(ai, monkeypatch):
    asking = ai.make(ask_ai=True)

    async def refuse(**_):
        raise groq.RateLimitError("Limit reached: tokens per day (TPD)", body=None,
                                  response=httpx.Response(429, request=httpx.Request("POST", "https://example.com")))

    asking._groq.chat.completions.create = refuse
    with pytest.raises(groq.RateLimitError):
        await asking.groq.chat.completions.create(**REQUEST)
    assert "daily limit" in asking.stopped and asking.replies == {}
    limited = ai.make(ask_ai=True, max_requests=0)
    with pytest.raises(groq.RateLimitError):
        await limited.groq.chat.completions.create(**REQUEST)
    assert "limit of 0 requests" in limited.stopped and not ai.asked


async def test_a_lost_connection_is_tried_again(ai, monkeypatch):
    asking, tries = ai.make(ask_ai=True), []

    async def flaky(**request):
        tries.append(1)
        if len(tries) == 1:
            raise groq.APITimeoutError(request=httpx.Request("POST", "https://example.com"))
        return await ai.create(**request)

    async def no_wait(_):
        return None

    monkeypatch.setattr(world.asyncio, "sleep", no_wait)
    asking._groq.chat.completions.create = flaky
    await asking.groq.chat.completions.create(**REQUEST)
    assert len(tries) == 2 and asking.lookups == {"asked": 1} and not asking.stopped


async def test_jobs_are_read_one_by_one_whatever_batch_they_come_in(ai):
    made = ai.make()
    listing = {"title": "Python Developer", "description": "Django"}
    analysis = {"required_skills": ["Django"]}
    made.readings[world._reading_key(listing)] = {"prompt": world._reading_prompt(), "analysis": analysis,
                                                  "tokens": [3, 2], "seconds": 1.0}
    reply = await made._read([{"index": 0, "title": "Unknown", "description": ""}, {"index": 1, **listing}], [0, 0])
    assert json.loads(reply["content"]) == {"jobs": [{"index": 1, **analysis}]}
    assert made.lookups == {"missing": 1, "exact": 1}


# ── The other host of the same models ─────────────────────────────────────────

def _cloudflare(status, body):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        return httpx.Response(status, json=body)

    return cloudflare.Cloudflare("account", "token", httpx.MockTransport(answer)), sent


def _answer(**message):
    return {"choices": [{"message": message}], "usage": {"prompt_tokens": 4, "completion_tokens": 2, "neurons": 1.5}}


async def test_cloudflare_answers_like_groq():
    call = {"id": "c", "type": "function", "function": {"name": "submit_plan", "arguments": "{}"}}
    host, sent = _cloudflare(200, _answer(content=None, tool_calls=[call]))
    reply = await host.chat.completions.create(model="openai/gpt-oss-120b", messages=[], include_reasoning=False)
    assert sent == [{"model": "@cf/openai/gpt-oss-120b", "messages": []}]
    assert reply.choices[0].message.tool_calls[0].function.name == "submit_plan" and reply.usage.neurons == 1.5


async def test_cloudflare_refusals_mean_what_groqs_do():
    host, _ = _cloudflare(200, _answer(content="not json"))
    with pytest.raises(groq.BadRequestError, match="json_validate_failed"):
        await host.chat.completions.create(model="m", messages=[], response_format={"type": "json_schema"})
    host, _ = _cloudflare(429, {"errors": [{"message": "you have used up your daily free allocation of 10,000 neurons"}]})
    with pytest.raises(cloudflare.LimitReached):
        await host.chat.completions.create(model="m", messages=[])
    host, _ = _cloudflare(429, {"errors": [{"message": "too many requests"}]})
    with pytest.raises(groq.RateLimitError):
        await host.chat.completions.create(model="m", messages=[])


def test_the_app_never_uses_the_test_host():
    app = market.FILE.parents[2] / "app"
    assert not [f for f in app.rglob("*.py") if "cloudflare" in f.read_text(encoding="utf-8").lower()]
