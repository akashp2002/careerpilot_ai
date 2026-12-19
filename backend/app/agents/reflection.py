"""
Reflection: after ranking, decide whether the results are good enough, and if
not, why (see diagnosis.py).

If fewer than MIN_STRONG_MATCHES jobs are a good match or better (a shown
score of STRONG_MATCH_SCORE: the matcher maps scores so the "good" tier
starts at 60) and have every skill the user insists on, the graph loops back to the planner with the main reason the
other jobs missed, at most MAX_BROADEN_ROUNDS times. It stops sooner when a
wider round added no good match, since another is unlikely to: each costs AI
calls and the user's time. A search that ends short says what the user could
change.

The decision is recorded in the search log, so the user can see why the
assistant searched again or stopped.
"""

import os

from app.agents.diagnosis import diagnose, suggestions
from app.agents.state import GraphState
from app.core.must_haves import lacks_must_have

STRONG_MATCH_SCORE = float(os.getenv("STRONG_MATCH_SCORE", "60"))
MIN_STRONG_MATCHES = int(os.getenv("MIN_STRONG_MATCHES", "4"))
MAX_BROADEN_ROUNDS = 2


def _added_nothing(log: list[dict], strong: int) -> bool:
    """Whether the last wider round brought no new good match."""
    last = next((i for i in range(len(log) - 1, -1, -1) if log[i].get("step") == "reflect"), None)
    if last is None:
        return False
    before = log[last]
    if not any(e.get("step") == "search" for e in log[last + 1:]):
        # Only re-ranked since: a search that had stopped stays stopped
        return before.get("decision") == "stalled"
    # Asking a failed board again isn't a wider round
    return before.get("problem") != "board_failed" and strong <= before.get("strong_matches", 0)


def reflect_node(state: GraphState) -> dict:
    ranked = state.get("ranked_jobs") or []
    strong = sum(1 for job in ranked if job.get("match_score", 0) >= STRONG_MATCH_SCORE and not lacks_must_have(job))
    search_round = state.get("search_round", 0)
    log = state.get("search_log") or []

    entry = {
        "step": "reflect",
        "round": search_round,
        "ranked": len(ranked),
        "strong_matches": strong,
        "threshold": STRONG_MATCH_SCORE,
        "needed": MIN_STRONG_MATCHES,
    }
    if strong >= MIN_STRONG_MATCHES:
        entry["decision"] = "enough"
    else:
        tried = {e["problem"] for e in log if e.get("step") == "reflect" and e.get("problem")}
        found = diagnose(state, tried)
        if search_round >= MAX_BROADEN_ROUNDS:
            entry["decision"] = "limit"
        elif found["problem"] != "board_failed" and _added_nothing(log, strong):
            entry["decision"] = "stalled"
        else:
            entry["decision"] = "broaden"
        if entry["decision"] == "broaden":
            entry |= found
        else:
            entry |= {"counts": found["counts"], "suggestions": suggestions(state)}

    return {"next_step": "broaden" if entry["decision"] == "broaden" else "review", "search_log": [entry]}


def route_after_reflect(state: GraphState) -> str:
    return "broaden" if state.get("next_step") == "broaden" else "hitl"
