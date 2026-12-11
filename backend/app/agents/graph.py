import asyncio

import httpx
from langgraph.errors import NodeTimeoutError
from langgraph.graph import END, StateGraph
from langgraph.types import RetryPolicy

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


def is_transient(error: Exception) -> bool:
    """Failures worth running a node again for: it ran out of time, or a
    network call or the database dropped. A bug (ValueError, KeyError...)
    would only fail again, so it isn't retried."""
    if isinstance(error, (NodeTimeoutError, asyncio.TimeoutError, TimeoutError, ConnectionError,
                          httpx.TransportError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    # Database connection errors (asyncpg, psycopg) without importing the drivers here
    return type(error).__name__ in {"ConnectionDoesNotExistError", "InterfaceError", "OperationalError",
                                    "CannotConnectNowError"}


def retry(attempts: int) -> RetryPolicy:
    return RetryPolicy(max_attempts=attempts, initial_interval=1.0, backoff_factor=2.0, max_interval=8.0,
                       retry_on=is_transient)


# Per node: (attempts, seconds before an attempt is stopped). Each node
# already falls back inside (Groq -> Gemini -> rules, a failed job board is
# skipped), so these are for what those can't absorb: a hung call or a
# dropped connection. Analysis is allowed the longest: on the Gemini fallback
# 25 postings can take two minutes.
NODE_POLICIES = {
    "planner": (2, 120),
    "broaden": (2, 120),
    "job_search": (3, 90),
    "jd_analysis": (2, 300),
    "matching_ranking": (2, 120),
}

builder = StateGraph(GraphState)


def _add(name: str, node) -> None:
    if name in NODE_POLICIES:
        attempts, seconds = NODE_POLICIES[name]
        builder.add_node(name, node, retry_policy=retry(attempts), timeout=seconds)
    else:
        builder.add_node(name, node)


_add("planner", planner_node)
_add("job_search", job_search_node)
_add("jd_analysis", jd_analysis_node)
_add("matching_ranking", matching_ranking_node)
_add("reflect", reflect_node)
_add("broaden", broaden_node)
_add("hitl", hitl_node)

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
