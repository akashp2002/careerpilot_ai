import logging
from langgraph.types import interrupt
from app.agents.state import GraphState

logger = logging.getLogger(__name__)


def hitl_node(state: GraphState) -> GraphState:
    """
    Pauses for human review. Resume payload shape:
      {"approved": True}
      OR
      {"approved": False, "updated_preferences": {...}}
    """
    # The ranked jobs are already in the graph state; keep the interrupt
    # payload small so they aren't stored a second time in the checkpoint.
    feedback = interrupt({
        "message": "Review results",
        "job_count": len(state.get("ranked_jobs", [])),
    })

    state["user_feedback"] = feedback

    if not feedback.get("approved") and "updated_preferences" in feedback:
        state["preferences"] = {**state["preferences"], **feedback["updated_preferences"]}
        state["iteration"] = state.get("iteration", 0) + 1

    logger.debug("HITL feedback applied: approved=%s iteration=%s", feedback.get("approved"), state.get("iteration"))

    return state