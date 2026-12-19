import asyncio
import json
import logging
import os

from dotenv import load_dotenv, find_dotenv
from upstash_redis.asyncio import Redis

load_dotenv(find_dotenv())

logger = logging.getLogger(__name__)

CACHE_TTL_HOURS = 24  # job postings/requirements can change; don't cache indefinitely
# The Upstash client has no request timeout of its own; a slow cache must
# never hold up a search, so give up and treat it as a miss.
CACHE_TIMEOUT_SECONDS = 5

# Fields that come from the listing itself, not from the LLM analysis -
# these are always taken fresh from the job board, never from the cache.
_LISTING_FIELDS = (
    "id", "source", "title", "company", "location", "redirect_url",
    "salary_min", "salary_max", "salary_currency", "posted_at", "remote", "posting_skills",
)

# Async Upstash client: cache lookups are network calls (REST), so a sync
# client would block the event loop for every other request in flight.
_url = os.getenv("UPSTASH_REDIS_REST_URL")
_token = os.getenv("UPSTASH_REDIS_REST_TOKEN")
redis_client: Redis | None = Redis(url=_url, token=_token) if _url and _token else None


# Bumped whenever analysis changes, so improved analyses aren't masked by
# cached old ones for a day
ANALYSIS_VERSION = "v3"  # v3: listings carry posted_at and remote


def _get_cache_key(job_id: str, source: str) -> str:
    """Generate a consistent cache key for a job listing."""
    return f"job_analysis:{ANALYSIS_VERSION}:{source}:{job_id}"


async def get_cached_analyses(listings: list[dict]) -> dict[tuple[str, str], dict]:
    """
    Looks up cached analysis results for the given listings.
    Returns a dict keyed by (job_id, source) for entries still within TTL.
    """
    if not listings or not redis_client:
        return {}

    cache_keys = []
    mapping = {}
    for job in listings:
        job_id = str(job.get("id", ""))
        source = str(job.get("source", ""))
        if job_id and source:
            key = _get_cache_key(job_id, source)
            cache_keys.append(key)
            mapping[key] = (job_id, source)

    if not cache_keys:
        return {}

    try:
        results = await asyncio.wait_for(redis_client.mget(*cache_keys), CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Redis mget failed, continuing without cache: %s", e)
        return {}

    cache_map = {}
    for key, result_str in zip(cache_keys, results):
        if not result_str:
            continue
        try:
            analysis_data = json.loads(result_str) if isinstance(result_str, str) else result_str
            cache_map[mapping[key]] = analysis_data
        except Exception as e:
            logger.warning("Could not parse cached analysis for %s: %s", key, e)

    return cache_map


async def save_to_cache(analyzed_jobs: list[dict]) -> None:
    """Upserts freshly analyzed jobs into the cache in one round trip."""
    if not analyzed_jobs or not redis_client:
        return

    ttl_seconds = CACHE_TTL_HOURS * 3600
    pipeline = redis_client.pipeline()
    queued = 0

    for job in analyzed_jobs:
        job_id = str(job.get("id", ""))
        source = str(job.get("source", ""))
        if not job_id or not source:
            continue

        analysis_fields = {k: v for k, v in job.items() if k not in _LISTING_FIELDS}
        pipeline.set(_get_cache_key(job_id, source), json.dumps(analysis_fields), ex=ttl_seconds)
        queued += 1

    if not queued:
        return

    try:
        await asyncio.wait_for(pipeline.exec(), CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Redis pipeline write failed for %d jobs: %s", queued, e)


async def close_cache() -> None:
    if redis_client:
        await redis_client.close()
