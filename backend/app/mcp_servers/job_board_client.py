"""
MCP client for the job-board tools.

Connects to the FastMCP server in-process (memory transport): calls still go
through the MCP protocol and tool schemas, but no subprocess is started.
Previously every call spawned `python -m app.mcp_servers.job_board_server`,
which on a 1 GB instance meant ~10 cold Python processes per search.

Results are kept for a while: the planner probes a title before choosing it
and the search then fetches the same title, a broadened search repeats the
first round's calls, and people search for the same jobs. With the cache
those repeats cost no API calls (Adzuna's free quota is small, so its results
are kept for hours). When a board fails or refuses a call, results from
earlier in the day are used instead of none.
"""

import json
import logging
import time

from fastmcp import Client

from app.core.job_locations import place_key
from app.mcp_servers.job_board_server import mcp

RESULT_TTL_SECONDS = 10 * 60
ADZUNA_TTL_SECONDS = 6 * 60 * 60
# How old a result may be when the board can't give a newer one
STALE_TTL_SECONDS = 24 * 60 * 60
MAX_CACHED_RESULTS = 500

logger = logging.getLogger(__name__)

_results: dict[str, tuple[float, list[dict]]] = {}


def _key(tool_name: str, arguments: dict) -> str:
    return json.dumps([tool_name, arguments], sort_keys=True).lower()


def is_cached(tool_name: str, arguments: dict) -> bool:
    ttl = ADZUNA_TTL_SECONDS if tool_name == "search_jobs" else RESULT_TTL_SECONDS
    return _younger_than(ttl, _key(tool_name, arguments))


def _younger_than(seconds: float, key: str) -> bool:
    entry = _results.get(key)
    return entry is not None and time.monotonic() - entry[0] < seconds


def clear_cache() -> None:
    _results.clear()


async def _call_tool(tool_name: str, arguments: dict) -> list[dict]:
    key = _key(tool_name, arguments)
    if is_cached(tool_name, arguments):
        return [dict(job) for job in _results[key][1]]

    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, arguments, raise_on_error=False)
    if result.is_error:
        if _younger_than(STALE_TTL_SECONDS, key):
            logger.warning("MCP tool '%s' failed; using its results from earlier today", tool_name)
            return [dict(job) for job in _results[key][1]]
        raise RuntimeError(f"MCP tool '{tool_name}' failed: {result.content}")
    data = result.data or []

    if key not in _results and len(_results) >= MAX_CACHED_RESULTS:
        oldest = min(_results, key=lambda k: _results[k][0])
        del _results[oldest]
    _results[key] = (time.monotonic(), data)
    return [dict(job) for job in data]


def adzuna_arguments(role: str, location: str, results_limit: int = 10, page: int = 1) -> dict:
    return {"role": role, "location": location, "results_limit": results_limit, "page": page}


async def search_adzuna_via_mcp(role: str, location: str, results_limit: int = 10, page: int = 1) -> list[dict]:
    return await _call_tool("search_jobs", adzuna_arguments(role, location, results_limit, page))


def company_arguments(role: str, location: str, results_limit: int = 10, page: int = 1) -> dict:
    return {"role": role, "location": location, "results_limit": results_limit, "page": page}


async def search_company_jobs_via_mcp(role: str, location: str, results_limit: int = 10, page: int = 1) -> list[dict]:
    return await _call_tool("search_company_jobs", company_arguments(role, location, results_limit, page))


async def search_remoteok_via_mcp(role: str, results_limit: int = 10) -> list[dict]:
    return await _call_tool(
        "search_remoteok_jobs",
        {"role": role, "results_limit": results_limit},
    )


def listing_key(job: dict) -> str:
    """Same job posted twice (two sources, or two search terms) -> same key.
    The same title at the same company in another city is another job."""
    place = place_key(job.get("location") or "", bool(job.get("remote")))
    return f"{(job.get('title') or '').strip().lower()}|{(job.get('company') or '').strip().lower()}|{place}"


def _dedupe_listings(listings: list[dict]) -> list[dict]:
    """Dedupes cross-posted jobs by normalized title, company and city, then
    orders them deterministically so repeated searches with the same
    underlying jobs consistently select the same subset - maximizing JD
    Analysis cache hit rate across runs, since the external APIs don't
    guarantee stable ordering between calls.

    Sources are interleaved (one from each in turn) rather than sorted one
    after another: only the first listings get analyzed, and sorting by
    source meant "adzuna" always filled every slot before any "remoteok"
    job, so remote jobs never appeared once Adzuna had enough results.
    """
    # When a job is cross-posted, the company's own posting wins: it has the
    # full description and a direct apply link
    best: dict[str, dict] = {}
    for job in listings:
        key = listing_key(job)
        if key not in best or (job.get("source") == "company" and best[key].get("source") != "company"):
            best[key] = job
    by_source: dict[str, list[dict]] = {}
    for job in best.values():
        by_source.setdefault(job.get("source") or "", []).append(job)

    queues = [sorted(jobs, key=lambda j: j.get("id") or "") for _, jobs in sorted(by_source.items())]
    interleaved = []
    for i in range(max((len(q) for q in queues), default=0)):
        interleaved.extend(q[i] for q in queues if i < len(q))
    return interleaved
