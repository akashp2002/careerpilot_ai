"""
Keeps what the model read in a job posting, so the same text isn't read twice.

An analysis is stored under a hash of the posting's text, not its id. An
employer who edits a posting keeps its id but not its hash, so the new text is
read at once; and one posting listed under two ids (the same job in two cities)
is read once. The hash also covers the model, prompt and output format, so
changing any of them stops the old analyses from being used.
"""

import asyncio
import hashlib
import json
import logging
import os
from datetime import datetime, timezone

from dotenv import load_dotenv, find_dotenv
from upstash_redis.asyncio import Redis

from app.core import job_analyzer

load_dotenv(find_dotenv())

logger = logging.getLogger(__name__)

# Long is safe: an edited posting never matches its old analysis
CACHE_TTL_DAYS = 14
# The Upstash client has no request timeout of its own; a slow cache must
# never hold up a search, so give up and treat it as a miss.
CACHE_TIMEOUT_SECONDS = 5

# Fields that come from the listing itself, not from the LLM analysis -
# these are always taken fresh from the job board, never from the cache.
_LISTING_FIELDS = (
    "id", "source", "title", "company", "location", "redirect_url",
    "salary_min", "salary_max", "salary_currency", "posted_at", "remote", "posting_skills", "industries",
)

# Async Upstash client: cache lookups are network calls (REST), so a sync
# client would block the event loop for every other request in flight.
_url = os.getenv("UPSTASH_REDIS_REST_URL")
_token = os.getenv("UPSTASH_REDIS_REST_TOKEN")
redis_client: Redis | None = Redis(url=_url, token=_token) if _url and _token else None


# Bump when the rules that check the model's answer change (job_analyzer.py,
# jd_signals.py, skills.py): the hash can't see those
RULES_VERSION = "v4"  # v4: kept by the posting's text


def _hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8", "replace")).hexdigest()


def analysis_key(listing: dict) -> str:
    """Where this posting's analysis is kept: the same for the same text."""
    reader = _hash(job_analyzer.ANALYSIS_MODEL, job_analyzer.BATCH_SYSTEM_PROMPT,
                   json.dumps(job_analyzer.BATCH_SCHEMA, sort_keys=True), str(job_analyzer.ANALYSIS_DESCRIPTION_CHARS))
    # Sources differ in spacing and line breaks from one fetch to the next
    text = _hash(*(" ".join((listing.get(field) or "").split()) for field in ("title", "description")))
    return f"job_analysis:{RULES_VERSION}:{reader[:12]}:{text}"


def analysis_fields(job: dict) -> dict:
    """The part of an analyzed job that comes from reading the text."""
    return {k: v for k, v in job.items() if k not in _LISTING_FIELDS}


async def get_cached_analyses(listings: list[dict]) -> dict[tuple[str, str], dict]:
    """
    Looks up cached analysis results for the given listings.
    Returns a dict keyed by (job_id, source) for the postings already read.
    """
    if not listings or not redis_client:
        return {}

    key_of = {(job.get("id", ""), job.get("source", "")): analysis_key(job) for job in listings}
    keys = list(dict.fromkeys(key_of.values()))
    try:
        results = await asyncio.wait_for(redis_client.mget(*keys), CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Redis mget failed, continuing without cache: %s", e)
        return {}

    found = {}
    for key, value in zip(keys, results):
        if not value:
            continue
        try:
            found[key] = (json.loads(value) if isinstance(value, str) else value)["analysis"]
        except Exception as e:
            logger.warning("Could not parse cached analysis %s: %s", key, e)

    return {job: found[key] for job, key in key_of.items() if key in found}


async def save_to_cache(read: list[tuple[dict, dict]]) -> None:
    """Saves (listing, analyzed job) pairs in one round trip."""
    if not read or not redis_client:
        return

    pipeline = redis_client.pipeline()
    for listing, job in read:
        entry = {
            "analysis": analysis_fields(job),
            # For looking into a wrong analysis. Gemini may have answered if Groq couldn't
            "analyzed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model_asked": job_analyzer.ANALYSIS_MODEL,
        }
        pipeline.set(analysis_key(listing), json.dumps(entry), ex=CACHE_TTL_DAYS * 24 * 3600)

    try:
        await asyncio.wait_for(pipeline.exec(), CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Redis pipeline write failed for %d jobs: %s", len(read), e)


async def close_cache() -> None:
    if redis_client:
        await redis_client.close()
