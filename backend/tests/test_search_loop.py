"""The compiled graph end to end, with the job boards and LLMs replaced."""

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.agents import jd_analysis, job_search, matching, planner, reflection
from app.agents.graph import builder
from app.agents.planner import finalize_plan
from app.agents.routing import route_after_hitl
from app.mcp_servers import job_board_client

PREFS = {"role": "Data Engineer", "locations": ["Pune"], "remote_ok": True, "exclude": [], "seniority": "any"}


@pytest.fixture
def world(monkeypatch):
    """Fake job boards whose results grow with the page, and a fake ranker."""
    job_board_client.clear_cache()
    seen = {"plans": [], "analyzed": []}

    async def adzuna(role, location, results_limit=10, page=1):
        return [{"id": f"a-{role}-{location}-{page}-{i}", "source": "adzuna", "title": role,
                 "company": f"{location}-{page}-{i}", "description": f"Posting {location}-{page}-{i}"} for i in range(3)]

    async def remoteok(role, results_limit=10):
        return [{"id": f"r-{role}", "source": "remoteok", "title": role, "company": "Remote Co",
                 "description": "Remote posting"}]

    async def no_cache(jobs):
        return {}

    async def analyze(batch):
        seen["analyzed"].extend(j["id"] for j in batch)
        return [type("A", (), {"model_dump": lambda self, j=j: {**j, "required_skills": []}})() for j in batch]

    async def save(jobs):
        pass

    async def make_plan(prefs, profile, previous=None, feedback=None):
        seen["plans"].append(feedback)
        if previous:
            return planner.broaden_by_rules(previous, prefs), [], "rules"
        return finalize_plan({"search_terms": [prefs["role"]]}, prefs), [], "agent"

    async def no_plan_cache(*args):
        return None

    async def no_company_jobs(*args, **kwargs):
        return []

    monkeypatch.setattr(job_search, "search_adzuna_via_mcp", adzuna)
    monkeypatch.setattr(job_search, "search_remoteok_via_mcp", remoteok)
    monkeypatch.setattr(job_search, "search_company_jobs_via_mcp", no_company_jobs)
    monkeypatch.setattr(jd_analysis, "get_cached_analyses", no_cache)
    monkeypatch.setattr(jd_analysis, "analyze_job_batch", analyze)
    monkeypatch.setattr(jd_analysis, "save_to_cache", save)
    monkeypatch.setattr(planner, "make_plan", make_plan)
    monkeypatch.setattr(planner, "_get_cached_plan", no_plan_cache)
    monkeypatch.setattr(planner, "_save_cached_plan", no_plan_cache)
    yield seen, monkeypatch
    job_board_client.clear_cache()


def _ranker(strong_ids_per_call):
    """score_jobs stand-in: every job scores 40 except the first N, which score 80."""
    def score(profile, jobs, prefs=None, votes=None):
        n = strong_ids_per_call(len(jobs))
        return [{**job, "match_score": 80 if i < n else 40} for i, job in enumerate(jobs)]
    return score


async def _run(graph, config, graph_input):
    async for _ in graph.astream(graph_input, config=config, stream_mode="updates"):
        pass
    return (await graph.aget_state(config)).values


def _initial():
    return {"candidate_profile": {"skills": ["SQL"], "experience": []}, "preferences": dict(PREFS),
            "plan": {}, "search_round": 0, "seen_listing_keys": [], "search_log": [], "raw_listings": [],
            "analyzed_jobs": [], "ranked_jobs": [], "explanations": {}, "iteration": 0, "user_feedback": None}


async def test_too_few_strong_matches_broadens_twice_then_stops(world):
    seen, monkeypatch = world
    # One more good match each round: 4, 7, then 10 jobs ranked
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: {4: 1, 7: 2}.get(n, 3)))
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t1"}}

    values = await _run(graph, config, _initial())

    steps = [(e["step"], e["round"]) for e in values["search_log"]]
    assert steps == [
        ("plan", 0), ("search", 0), ("reflect", 0),
        ("plan", 1), ("search", 1), ("reflect", 1),
        ("plan", 2), ("search", 2), ("reflect", 2),
    ]
    assert [e["decision"] for e in values["search_log"] if e["step"] == "reflect"] == ["broaden", "broaden", "limit"]
    # the broadening plan saw the previous round's numbers
    assert seen["plans"][1]["strong_matches"] == 1
    # each listing analyzed once, and the jobs of every round are ranked together
    assert len(seen["analyzed"]) == len(set(seen["analyzed"]))
    assert len(values["ranked_jobs"]) == len(seen["analyzed"]) == (3 + 1) + 3 + 3  # page 1 + RemoteOK, page 2, page 3
    assert values["plan"]["pages"] == 3
    assert values["explanations"] == {}  # written on demand when a card is opened, not here


async def test_a_wider_round_that_adds_nothing_ends_the_search(world):
    _, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: 1))
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t8"}}

    values = await _run(graph, config, _initial())

    reflections = [e for e in values["search_log"] if e["step"] == "reflect"]
    assert [e["decision"] for e in reflections] == ["broaden", "stalled"]
    assert reflections[0]["problem"] == "few_jobs"
    assert [s["text"] for s in reflections[1]["suggestions"]] == ["Add another city"]  # remote is searched already


async def test_enough_strong_matches_stops_after_one_round(world):
    _, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: n))
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t2"}}

    values = await _run(graph, config, _initial())

    assert [e["step"] for e in values["search_log"]] == ["plan", "search", "reflect"]
    assert values["search_log"][-1]["decision"] == "enough"


async def test_refining_where_to_search_plans_a_new_search(world):
    seen, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: n))
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t3"}}
    await _run(graph, config, _initial())

    values = await _run(graph, config, Command(resume={
        "approved": False, "message": "only Mumbai", "updated_preferences": {"locations": ["Mumbai"]},
    }))

    assert values["iteration"] == 1
    # the log restarts with what the user asked, then the new plan
    assert [e["step"] for e in values["search_log"][:2]] == ["feedback", "plan"]
    assert values["search_log"][0]["message"] == "only Mumbai"
    assert values["plan"]["locations"][0] == "Mumbai"
    assert all("Mumbai" in job["company"] or job["source"] == "remoteok" for job in values["ranked_jobs"])


async def test_adding_a_place_keeps_the_jobs_already_found(world):
    seen, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: n))
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t7"}}
    first = await _run(graph, config, _initial())
    analyzed_before = len(seen["analyzed"])

    values = await _run(graph, config, Command(resume={
        "approved": False, "message": "add Mumbai", "updated_preferences": {"locations": ["Pune", "Mumbai"]},
    }))

    old_ids = {j["id"] for j in first["ranked_jobs"]}
    new_ids = {j["id"] for j in values["ranked_jobs"]}
    assert old_ids < new_ids  # nothing dropped, Mumbai jobs added
    assert any("Mumbai" in j["company"] for j in values["ranked_jobs"])
    # the kept jobs weren't fetched or analyzed again
    newly_analyzed = seen["analyzed"][analyzed_before:]
    assert not set(newly_analyzed) & old_ids and len(newly_analyzed) == len(new_ids - old_ids)
    plan_entry = next(e for e in values["search_log"] if e["step"] == "plan")
    assert plan_entry["kept"] == len(old_ids)


async def test_a_skipped_company_is_not_read_and_comes_back_when_allowed(world):
    seen, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: n))
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "skip"}}
    skipped, other = "a-Data Engineer-Pune-1-0", "a-Data Engineer-Pune-1-1"
    await _run(graph, config, {**_initial(), "preferences": {**PREFS, "avoid_companies": ["Pune-1-0"]}})
    assert skipped not in seen["analyzed"] and other in seen["analyzed"]

    plans = len(seen["plans"])
    await _run(graph, config, Command(resume={
        "approved": False, "rerank": True, "updated_preferences": {"avoid_companies": ["Pune-1-0", "Pune-1-1"]}}))
    assert len(seen["plans"]) == plans  # only hides a job already found
    await _run(graph, config, Command(resume={"approved": False, "updated_preferences": {"avoid_companies": []}}))
    assert len(seen["plans"]) > plans and skipped in seen["analyzed"]


def test_salary_change_only_reranks():
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"salary_min": 0}}}) == "matching_ranking"
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"remote_ok": False}}}) == "planner"
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"exclude": []}}}) == "planner"
    assert route_after_hitl({"user_feedback": {"approved": True}}) == "end"


async def test_iteration_changes_after_a_refinement(world):
    from app.agents.history import iteration_changes

    _, monkeypatch = world
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: n))
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t5"}}
    first = await _run(graph, config, _initial())
    assert (await iteration_changes(graph, "t5")) == {"iterations": [0], "comparison": None}

    second = await _run(graph, config, Command(resume={
        "approved": False, "message": "only Mumbai", "updated_preferences": {"locations": ["Mumbai"]},
    }))
    changes = await iteration_changes(graph, "t5")

    assert changes["iterations"] == [0, 1]
    comparison = changes["comparison"]
    assert (comparison["from_iteration"], comparison["to_iteration"]) == (0, 1)
    assert comparison["feedback"] == {"message": "only Mumbai", "changed": ["locations"]}
    assert [c["field"] for c in comparison["preference_changes"]] == ["locations"]
    old_ids = {j["id"] for j in first["ranked_jobs"]}
    new_ids = {j["id"] for j in second["ranked_jobs"]}
    assert {j["id"] for j in comparison["added"]} == new_ids - old_ids
    assert {j["id"] for j in comparison["removed"]} == old_ids - new_ids


async def test_rerank_with_ratings_reorders_without_a_new_search(world):
    from app.agents.history import iteration_changes

    seen, monkeypatch = world
    monkeypatch.setattr(reflection, "MIN_STRONG_MATCHES", 3)
    votes = []

    def ranker(profile, jobs, prefs=None, votes_=None):
        passed = {v["job_id"] for v in votes_ or [] if v["verdict"] < 0}
        ordered = [j for j in jobs if j["id"] not in passed] + [j for j in jobs if j["id"] in passed]
        return [{**job, "match_score": 80} for job in ordered]

    async def load(user_id):
        assert user_id == "u1"
        return list(votes)

    monkeypatch.setattr(matching, "score_jobs", ranker)
    monkeypatch.setattr(matching, "load_votes", load)
    graph = builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "u1:t6"}}
    first = await _run(graph, config, _initial())
    searches = len(seen["plans"])

    top = first["ranked_jobs"][0]["id"]
    votes.append({"job_id": top, "verdict": -1, "job": {"id": top}})
    second = await _run(graph, config, Command(resume={"approved": False, "rerank": True}))

    assert len(seen["plans"]) == searches  # no new search: straight back to ranking
    assert second["ranked_jobs"][-1]["id"] == top and second["iteration"] == 1
    comparison = (await iteration_changes(graph, "u1:t6"))["comparison"]
    assert comparison["feedback"] == {"message": "", "changed": ["your ratings"]}
    assert comparison["added"] == comparison["removed"] == comparison["preference_changes"] == []
    assert any(m["id"] == top and m["previous_rank"] == 1 for m in comparison["moved"])


def test_a_pay_change_says_what_it_checked():
    from app.agents.history import compare

    hidden_already = {"id": "tiny", "salary_min": 200000, "salary_max": 300000, "salary_currency": "INR"}
    jobs = [
        {"id": "low", "salary_min": 500000, "salary_max": 900000, "salary_currency": "INR"},
        {"id": "high", "salary_min": 1500000, "salary_max": 2500000, "salary_currency": "INR"},
        {"id": "usd", "salary_min": 90000, "salary_max": 120000, "salary_currency": "USD"},
        {"id": "unlisted"},
    ]
    prefs = {"role": "Data Engineer", "salary_currency": "INR"}
    analyzed = [hidden_already, *jobs]
    before = {"preferences": prefs | {"salary_min": 800000}, "analyzed_jobs": analyzed, "ranked_jobs": jobs}
    after = {"preferences": prefs | {"salary_min": 1200000}, "analyzed_jobs": analyzed, "ranked_jobs": jobs[1:]}

    # only "low" was on screen and is now under the minimum; "tiny" was hidden already
    assert compare(before, after)["pay"] == {
        "minimum": 1200000, "below_minimum": 1, "meeting_minimum": 1, "not_listing_pay": 1, "other_currency": 1,
    }
    assert compare(before, before)["pay"] is None  # pay didn't change
