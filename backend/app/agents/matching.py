import asyncio
import logging

from langchain_core.runnables import RunnableConfig

from app.agents.state import GraphState
from app.core.matcher import score_jobs
from app.ranking.votes import load_votes, user_of_session

logger = logging.getLogger(__name__)


async def matching_ranking_node(state: GraphState, config: RunnableConfig) -> dict:
    candidate_profile = state.get("candidate_profile", {})
    analyzed_jobs = state.get("analyzed_jobs", [])
    preferences = state.get("preferences", {})

    # The user's thumbs up/down, from this search and earlier ones
    user_id = user_of_session((config.get("configurable") or {}).get("thread_id", ""))
    votes = await load_votes(user_id) if user_id else []

    logger.info("Ranking %d jobs (%d of the user's votes)", len(analyzed_jobs), len(votes))
    # Embedding is CPU work: a worker thread keeps the event loop serving
    # other requests, and lets the node's timeout fire
    ranked = await asyncio.to_thread(score_jobs, candidate_profile, analyzed_jobs, preferences, votes)
    return {"ranked_jobs": ranked}
