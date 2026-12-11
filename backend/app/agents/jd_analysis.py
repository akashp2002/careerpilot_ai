import asyncio
import logging

from app.agents.state import GraphState
from app.core.job_analyzer import analyze_job_batch
from app.core.job_cache import get_cached_analyses, save_to_cache

MAX_LISTINGS_TO_ANALYZE = 25
# A broadened round adds this many more, so a search analyzes at most 25 + 2 * 15
MAX_NEW_LISTINGS_PER_BROADEN = 15
BATCH_SIZE = 5
MAX_CONCURRENT_BATCHES = 5

logger = logging.getLogger(__name__)


async def jd_analysis_node(state: GraphState) -> GraphState:
    search_round = state.get("search_round", 0)
    limit = MAX_LISTINGS_TO_ANALYZE if search_round == 0 else MAX_NEW_LISTINGS_PER_BROADEN
    raw_listings = state.get("raw_listings", [])[:limit]
    # A broadened round's listings are all new (job_search drops ones seen
    # before), so they're added to the jobs already analyzed.
    previous = state.get("analyzed_jobs", []) if search_round > 0 else []

    cache_map = await get_cached_analyses(raw_listings)

    cached_results = []
    needs_analysis = []
    for job in raw_listings:
        key = (job.get("id", ""), job.get("source", ""))
        if key in cache_map:
            cached_results.append({**job, **cache_map[key]})
        else:
            needs_analysis.append(job)

    logger.info("%d from cache, analyzing %d fresh (batches of %d)", len(cached_results), len(needs_analysis), BATCH_SIZE)

    analyzed = list(cached_results)

    if needs_analysis:
        batches = [needs_analysis[i:i + BATCH_SIZE] for i in range(0, len(needs_analysis), BATCH_SIZE)]
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_BATCHES)

        async def analyze_batch_with_limit(batch: list[dict]):
            async with semaphore:
                return await analyze_job_batch(batch)

        batch_results = await asyncio.gather(
            *(analyze_batch_with_limit(batch) for batch in batches),
            return_exceptions=True,
        )

        fresh_analyzed = []
        for batch, result in zip(batches, batch_results):
            if isinstance(result, Exception):
                # analyze_job_batch falls back to rules itself; this is a bug guard
                titles = [j.get("title") for j in batch]
                logger.warning("Batch failed for %s: %r", titles, result)
                continue
            fresh_analyzed.extend([r.model_dump() for r in result])

        by_rules = sum(job.get("analysis_method") == "rules" for job in fresh_analyzed)
        if by_rules:
            logger.warning("%d of %d jobs analyzed by rules only", by_rules, len(fresh_analyzed))
        # Rules-only analyses aren't cached, so the model gets another go next time
        await save_to_cache([job for job in fresh_analyzed if job.get("analysis_method") != "rules"])
        analyzed.extend(fresh_analyzed)

    state["analyzed_jobs"] = previous + analyzed
    return state