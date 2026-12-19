"""
Plays one scenario: the user's words go to the real agent, from reading the
request to the ranked list, and then their next words or ratings.

It follows POST /api/jobs/chat and /api/jobs/resume step by step, without the
login, the quotas and the database.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.agents.graph import build_graph
from app.core.avoid import LIST_KINDS, lifted_by, needs_skill, offer_for, with_saved
from app.core.job_locations import location_matches
from app.core.refine_tool import refine_with_tool
from app.core.search_intent import IntentError, interpret_new_search, interpret_refinement
from app.ranking.votes import job_snapshot
from evals.agent.world import AI, JobBoards, replaced

HERE = Path(__file__).parent
CURRENCY = "INR"


@dataclass
class Step:
    """What the user got after saying or rating something."""
    asked: bool                 # the agent asked a question instead of searching
    reply: str
    preferences: dict
    ranked: list[dict]
    log: list[dict]
    read: set[str] = field(default_factory=set)        # ids of the jobs the model read
    rounds: list[list[dict]] = field(default_factory=list)  # the ranking after each search round
    passed_on: str | None = None


@dataclass
class Played:
    scenario: dict
    steps: list[Step]
    adzuna_calls: list[dict]
    tokens: int
    seconds: float
    lookups: dict
    tools: list[str]
    error: str | None = None


def load_scenarios() -> list[dict]:
    return json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))


def load_candidates() -> dict[str, dict]:
    """By id. Some use the profile of a ranking candidate. A job still held is
    given a fixed end date, so "3.1 years" is the same next month."""
    ranking = {c["id"]: c["profile"] for c in json.loads(
        (HERE.parent / "ranking" / "candidates.json").read_text(encoding="utf-8"))}
    out = {}
    for candidate in json.loads((HERE / "candidates.json").read_text(encoding="utf-8")):
        profile = candidate.get("profile") or ranking[candidate["same_as"]]
        jobs = [{**job, "end_date": "Dec 2026" if job.get("end_date") == "Present" else job.get("end_date")}
                for job in profile["experience"]]
        out[candidate["id"]] = {**candidate, "profile": {**profile, "experience": jobs}}
    return out


def _fits(job: dict, wanted: dict) -> bool:
    if "place" in wanted and not location_matches(job.get("location"), bool(job.get("remote")), wanted["place"]):
        return False
    if "company" in wanted and job.get("company") != wanted["company"]:
        return False
    return "skill" not in wanted or needs_skill(job, wanted["skill"])


async def play(scenario: dict, candidates: dict, boards: JobBoards, ai: AI) -> Played:
    profile = candidates[scenario["who"]]["profile"]
    if scenario.get("no_city"):
        profile = {**profile, "basics": {}}
    down = scenario.get("down") or []
    votes: list[dict] = []
    boards.start(down)
    # With "all_ai" the AI goes away once the request is read: without it the
    # app can only say "try again"
    ai.start(scenario["id"], [d for d in down if d != "all_ai"])
    steps: list[Step] = []
    error = None
    graph = build_graph(MemorySaver())
    config = {"configurable": {"thread_id": f"eval:{scenario['id']}"}}

    async def run(graph_input, reply: str, passed_on: str | None = None) -> None:
        rounds, logged = [], len(steps[-1].log) if steps else 0
        state: dict = {}
        async for state in graph.astream(graph_input, config=config, stream_mode="values"):
            log = state.get("search_log") or []
            if log and log[-1].get("step") == "reflect" and len(log) != logged:
                logged = len(log)
                rounds.append(state.get("ranked_jobs") or [])
        state = (await graph.aget_state(config)).values
        steps.append(Step(False, reply, state["preferences"], state["ranked_jobs"], state["search_log"],
                          {job["id"] for job in state["analyzed_jobs"]}, rounds, passed_on))

    def asked(reply: str) -> None:
        before = steps[-1] if steps else Step(True, "", {}, [], [])
        steps.append(Step(True, reply, before.preferences, before.ranked, before.log, before.read))

    with replaced(boards, ai, votes):
        try:
            intent = await interpret_new_search(scenario["say"], scenario.get("before") or [], profile, CURRENCY)
            if intent.action == "clarify":
                asked(intent.reply)
            else:
                ai.down |= set(down)
                saved = [{"id": i, "currency": None, **s} for i, s in enumerate(scenario.get("saved") or [])]
                await run({
                    "candidate_profile": profile, "preferences": with_saved(intent.preferences, saved),
                    "plan": {}, "search_round": 0, "seen_listing_keys": [], "search_log": [], "raw_listings": [],
                    "pending_listings": [], "analyzed_jobs": [], "ranked_jobs": [], "explanations": {},
                    "iteration": 0, "user_feedback": None}, intent.reply)
            for move in scenario.get("then") or []:
                now = steps[-1]
                if "pass_on" in move:
                    job = next((j for j in now.ranked if _fits(j, move["pass_on"])), None)
                    if job is None:
                        raise LookupError("the job to pass on isn't in the results")
                    votes.insert(0, {"job_id": job["id"], "session_id": config["configurable"]["thread_id"], "verdict": -1,
                                     "job": job_snapshot(job), "reason": move["reason"], "detail": move.get("detail")})
                    updates = {}
                    offer = offer_for(move["reason"], job, now.preferences) if move.get("accept") else None
                    if offer:
                        name = LIST_KINDS[offer["kind"]]
                        updates = {name: [*(now.preferences.get(name) or []), offer["options"][0]]}
                    feedback = {"approved": False, "rerank": True, **({"updated_preferences": updates} if updates else {})}
                    await run(Command(resume=feedback), "", job["id"])
                    continue
                try:
                    intent, updates = await refine_with_tool(move["say"], now.preferences, profile, CURRENCY, now.ranked)
                except IntentError:
                    intent, updates = await interpret_refinement(move["say"], now.preferences, profile, CURRENCY)
                if not updates:
                    asked(intent.reply)
                    continue
                updates |= lifted_by(updates, now.preferences)
                await run(Command(resume={"approved": False, "message": move["say"], "updated_preferences": updates}),
                          intent.reply)
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:160]}"
    return Played(scenario, steps, boards.adzuna_calls, ai.tokens, ai.seconds, dict(ai.lookups), ai.tools_called, error)
