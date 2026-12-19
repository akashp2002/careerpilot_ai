import logging

from langgraph.types import interrupt

from app.agents.job_search import is_remote_location
from app.agents.state import GraphState

logger = logging.getLogger(__name__)


def removed_places(before: dict, now: dict) -> list[str]:
    """Places the user searched once and then took out, so that a wider search
    doesn't bring them back. Asking for one again clears it."""
    current = {p.strip().lower() for p in now.get("locations") or []}
    places = [*(before.get("removed_locations") or []), *(before.get("locations") or [])]
    return [p for p in dict.fromkeys(places) if p and not is_remote_location(p) and p.strip().lower() not in current]


def hitl_node(state: GraphState) -> dict:
    """
    Pauses for human review. Resume payload shape:
      {"approved": True}
      {"approved": False, "updated_preferences": {...}, "message": "..."}
      {"approved": False, "rerank": True}   re-rank with the user's thumbs up/down
    """
    # The ranked jobs are already in the graph state; keep the interrupt
    # payload small so they aren't stored a second time in the checkpoint.
    feedback = interrupt({
        "message": "Review results",
        "job_count": len(state.get("ranked_jobs", [])),
    })
    update: dict = {"user_feedback": feedback}

    if not feedback.get("approved") and ("updated_preferences" in feedback or feedback.get("rerank")):
        changes = feedback.get("updated_preferences") or {}
        # The settings before this change: a new search keeps the jobs
        # already found that still fit (see jobs_that_still_fit)
        update["user_feedback"] = {**feedback, "previous_preferences": state.get("preferences") or {}}
        preferences = {**state["preferences"], **changes}
        removed = removed_places(state["preferences"], preferences)
        if removed or "removed_locations" in preferences:
            preferences["removed_locations"] = removed
        update["preferences"] = preferences
        update["iteration"] = state.get("iteration", 0) + 1
        update["search_log"] = [{
            "step": "feedback",
            "round": state.get("search_round", 0),
            "message": feedback.get("message") or "",
            "changed": sorted(changes) or (["your ratings"] if feedback.get("rerank") else []),
        }]

    logger.debug("HITL feedback applied: approved=%s iteration=%s", feedback.get("approved"),
                 update.get("iteration", state.get("iteration")))
    return update
