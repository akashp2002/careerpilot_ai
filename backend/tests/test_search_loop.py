"""The compiled graph end to end, with the job boards and LLMs replaced."""

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.agents import explanation, jd_analysis, job_search, matching, planner, reflection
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
                 "company": f"{location}-{page}-{i}"} for i in range(3)]

    async def remoteok(role, results_limit=10):
        return [{"id": f"r-{role}", "source": "remoteok", "title": role, "company": "Remote Co"}]

    async def no_cache(jobs):
        return {}

    async def analyze(batch):
        seen["analyzed"].extend(j["id"] for j in batch)
        return [type("A", (), {"model_dump": lambda self, j=j: {**j, "required_skills": []}})() for j in batch]

    async def save(jobs):
        pass

    async def explain(summary, job):
        return f"why {job['id']}"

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
    monkeypatch.setattr(explanation, "generate_explanation", explain)
    monkeypatch.setattr(planner, "make_plan", make_plan)
    monkeypatch.setattr(planner, "_get_cached_plan", no_plan_cache)
    monkeypatch.setattr(planner, "_save_cached_plan", no_plan_cache)
    yield seen, monkeypatch
    job_board_client.clear_cache()


def _ranker(strong_ids_per_call):
    """score_jobs stand-in: every job scores 40 except the first N, which score 80."""
    def score(profile, jobs, prefs=None):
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
    monkeypatch.setattr(matching, "score_jobs", _ranker(lambda n: 1))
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
    assert values["explanations"]  # it still finishes with explanations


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


def test_salary_change_only_reranks():
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"salary_min": 0}}}) == "matching_ranking"
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"remote_ok": False}}}) == "planner"
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": {"exclude": []}}}) == "planner"
    assert route_after_hitl({"user_feedback": {"approved": True}}) == "end"
