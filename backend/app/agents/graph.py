from langgraph.graph import END, StateGraph

from app.agents.hitl import hitl_node
from app.agents.jd_analysis import jd_analysis_node
from app.agents.job_search import job_search_node
from app.agents.matching import matching_ranking_node
from app.agents.planner import broaden_node, planner_node
from app.agents.reflection import reflect_node, route_after_reflect
from app.agents.routing import route_after_hitl
from app.agents.state import GraphState

#   planner -> job_search -> jd_analysis -> matching_ranking -> reflect
#                  ^                                              |
#                  +---------------- broaden <--- too few strong matches
#                                                                 |
#                                         enough (or 2 rounds) -> hitl
#
# Explanations aren't written here: each job's is generated when its card is
# opened (GET /api/jobs/sessions/{id}/jobs/{job_id}/explanation), so a search
# makes no explanation calls for jobs nobody looks at.
builder = StateGraph(GraphState)

builder.add_node("planner", planner_node)
builder.add_node("job_search", job_search_node)
builder.add_node("jd_analysis", jd_analysis_node)
builder.add_node("matching_ranking", matching_ranking_node)
builder.add_node("reflect", reflect_node)
builder.add_node("broaden", broaden_node)
builder.add_node("hitl", hitl_node)

builder.set_entry_point("planner")
builder.add_edge("planner", "job_search")
builder.add_edge("job_search", "jd_analysis")
builder.add_edge("jd_analysis", "matching_ranking")
builder.add_edge("matching_ranking", "reflect")
builder.add_conditional_edges(
    "reflect",
    route_after_reflect,
    {"broaden": "broaden", "hitl": "hitl"},
)
builder.add_edge("broaden", "job_search")

builder.add_conditional_edges(
    "hitl",
    route_after_hitl,
    {
        "end": END,
        "planner": "planner",
        "matching_ranking": "matching_ranking",
    },
)


def build_graph(checkpointer):
    """Compiles the graph against an already-open checkpointer connection."""
    return builder.compile(checkpointer=checkpointer)
