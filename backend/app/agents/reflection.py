"""
Reflection: after ranking, decide whether the results are good enough.

If fewer than MIN_STRONG_MATCHES jobs score at least STRONG_MATCH_SCORE,
the graph loops back to the planner to broaden the search (more titles,
deeper pages, nearby cities, remote), at most MAX_BROADEN_ROUNDS times.
The decision is recorded in the search log, so the user can see why the
assistant searched again or stopped.
"""

import os

from app.agents.state import GraphState

# Calibrated on live searches: good fits typically score 50-85, and
# results with fewer than 4 of them looked thin.
STRONG_MATCH_SCORE = float(os.getenv("STRONG_MATCH_SCORE", "50"))
MIN_STRONG_MATCHES = int(os.getenv("MIN_STRONG_MATCHES", "4"))
MAX_BROADEN_ROUNDS = 2


def reflect_node(state: GraphState) -> GraphState:
    ranked = state.get("ranked_jobs") or []
    strong = sum(1 for job in ranked if job.get("match_score", 0) >= STRONG_MATCH_SCORE)
    search_round = state.get("search_round", 0)

    if strong >= MIN_STRONG_MATCHES:
        decision = "enough"
    elif search_round >= MAX_BROADEN_ROUNDS:
        decision = "limit"
    else:
        decision = "broaden"

    state["next_step"] = "broaden" if decision == "broaden" else "explain"
    state["search_log"] = [*(state.get("search_log") or []), {
        "step": "reflect",
        "round": search_round,
        "ranked": len(ranked),
        "strong_matches": strong,
        "threshold": STRONG_MATCH_SCORE,
        "needed": MIN_STRONG_MATCHES,
        "decision": decision,
    }]
    return state


def route_after_reflect(state: GraphState) -> str:
    return "broaden" if state.get("next_step") == "broaden" else "explanation"
