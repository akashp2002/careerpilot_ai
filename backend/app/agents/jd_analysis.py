"""
Reads the job postings: what each one requires.

A search can find more jobs than the model may read, so the ones that look
closest to the resume are read first (app/core/shortlist.py). The rest wait in
`pending_listings`; a broadened round chooses from them and its new listings
together.
"""

import asyncio
import logging

from app.agents.state import GraphState
from app.core.industries import industries_of
from app.core.job_analyzer import analyze_job_batch
from app.core.job_cache import analysis_fields, analysis_key, get_cached_analyses, save_to_cache
from app.core.must_haves import posting_skills
from app.core.shortlist import shortlist

MAX_LISTINGS_TO_ANALYZE = 25
# A broadened round adds this many more, so a search analyzes at most 25 + 2 * 15
MAX_NEW_LISTINGS_PER_BROADEN = 15
# Jobs beyond the limit whose analysis is already cached: they cost no AI call
MAX_EXTRA_CACHED = 15
# Waiting jobs are saved in every checkpoint, so only the most promising are kept
MAX_PENDING_LISTINGS = 100
BATCH_SIZE = 5
MAX_CONCURRENT_BATCHES = 5

logger = logging.getLogger(__name__)


async def jd_analysis_node(state: GraphState) -> dict:
    search_round = state.get("search_round", 0)
    limit = MAX_LISTINGS_TO_ANALYZE if search_round == 0 else MAX_NEW_LISTINGS_PER_BROADEN
    must_have = (state.get("preferences") or {}).get("must_have_skills")
    # This round's listings and any left unread by earlier ones, each with the
    # technologies and industries it names: the text itself isn't kept once it's analyzed
    found = [{**job, "posting_skills": posting_skills(job, must_have), "industries": industries_of(job)}
             for job in [*(state.get("raw_listings") or []), *(state.get("pending_listings") or [])]]
    # Embedding is CPU work, so it runs in a worker thread
    chosen, waiting = await asyncio.to_thread(
        shortlist, state.get("candidate_profile") or {}, found, state.get("preferences") or {}, limit,
    )

    cache_map = await get_cached_analyses([*chosen, *waiting])
    extra = [job for job in waiting if (job.get("id", ""), job.get("source", "")) in cache_map][:MAX_EXTRA_CACHED]
    if extra:
        added = {id(job) for job in extra}
        chosen = [*chosen, *extra]
        waiting = [job for job in waiting if id(job) not in added]

    cached_results = []
    needs_analysis = []
    copies: dict[str, list[dict]] = {}  # the same posting under other ids, by its text
    for job in chosen:
        key = (job.get("id", ""), job.get("source", ""))
        if key in cache_map:
            cached_results.append({**job, **cache_map[key]})
        elif (text := analysis_key(job)) in copies:
            copies[text].append(job)
        else:
            copies[text] = []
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

        read = []  # (listing, its analysis)
        for batch, result in zip(batches, batch_results):
            if isinstance(result, Exception):
                # analyze_job_batch falls back to rules itself; this is a bug guard
                titles = [j.get("title") for j in batch]
                logger.warning("Batch failed for %s: %r", titles, result)
                continue
            read.extend((listing, r.model_dump()) for listing, r in zip(batch, result))

        by_rules = sum(job.get("analysis_method") == "rules" for _, job in read)
        if by_rules:
            logger.warning("%d of %d jobs analyzed by rules only", by_rules, len(read))
        # Rules-only analyses aren't cached, so the model gets another go next time
        await save_to_cache([pair for pair in read if pair[1].get("analysis_method") != "rules"])
        for listing, job in read:
            # A copy keeps its own id, city, salary and link
            analyzed += [job, *({**copy, **analysis_fields(job)} for copy in copies[analysis_key(listing)])]

    # The listings are all new (job_search drops ones seen before), so they're
    # added to the jobs already analyzed. The planner starts that list: empty
    # for a new search, or the jobs a refinement keeps.
    update = {"analyzed_jobs": analyzed, "pending_listings": waiting[:MAX_PENDING_LISTINGS]}
    if len(found) > len(chosen):
        logger.info("Read %d of %d listings; %d wait for a wider search", len(chosen), len(found), len(waiting))
        update["search_log"] = [{
            "step": "read", "round": search_round, "found": len(found), "read": len(chosen), "waiting": len(waiting),
        }]
    return update
