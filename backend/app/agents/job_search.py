"""
Runs the planner's search plan against the job boards.

Fetches every (term, location, page) the plan asks for, within a budget of
fresh Adzuna calls (cached calls are free, see job_board_client.py), then:

- drops titles containing a word the plan excludes ("Sales Engineer" when
  "sales" is excluded)
- drops off-target titles: a listing must be the role of at least one search
  term (Adzuna's matching is loose and returned "Technical Support Engineer"
  for "Software Engineer")
- in a broadened round, passes on only listings not seen in earlier rounds,
  so they're analyzed once

Each round adds a "search" entry to the search log.
"""

import asyncio
from collections import Counter
from datetime import datetime, timezone
import logging
import re

from app.agents.state import GraphState
from app.core.avoid import ruled_out
from app.core.job_locations import is_remote_text, location_matches, remote_open_to_market
from app.mcp_servers.job_board_client import (
    _dedupe_listings,
    adzuna_arguments,
    is_cached,
    listing_key,
    search_adzuna_via_mcp,
    search_company_jobs_via_mcp,
    search_remoteok_via_mcp,
)
from app.mcp_servers.job_board_server import MAX_POSTING_AGE_DAYS, role_matches_title

# Calls are in-process HTTP requests rather than subprocesses, so a few
# can run at once.
MAX_CONCURRENT_SEARCHES = 5
# Fresh (uncached) Adzuna calls per round; the free plan allows few a day.
# Repeats of earlier calls come from the cache and don't count.
MAX_NEW_ADZUNA_CALLS = 8
MAX_NEW_ADZUNA_CALLS_BROADENED = 6
RESULTS_PER_CALL = 10

logger = logging.getLogger(__name__)


def is_remote_location(location: str) -> bool:
    return location.strip().lower() in {"remote", "anywhere", "work from home", "wfh"}


def plan_from_preferences(preferences: dict) -> dict:
    """The plan a search had before the planner existed (old checkpoints)."""
    return {
        "terms": preferences.get("_expanded_roles") or [preferences.get("role", "")],
        "locations": preferences.get("locations") or [""],
        "sources": ["adzuna", "remoteok", "companies"],
        "exclude": preferences.get("exclude") or [],
        "pages": 1,
    }


def exclusion_pattern(words: list[str]) -> re.Pattern | None:
    words = [w.strip().lower() for w in words if w and w.strip()]
    if not words:
        return None
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w) for w in words) + r")(?![a-z0-9])")


# "No fintech": an industry rarely appears in a job title, so these are looked
# for in the title, the company name and the description, with the words
# postings use for it. An industry not listed here is matched as written.
INDUSTRY_TERMS = {
    "fintech": ["fintech", "financial technology", "neobank", "digital lending", "lending platform",
                "payment gateway", "payments platform", "digital payments"],
    "crypto": ["crypto", "cryptocurrency", "blockchain", "web3", "defi", "nft"],
    "gambling": ["gambling", "betting", "casino", "real money gaming", "fantasy sports"],
    "edtech": ["edtech", "ed-tech", "education technology", "online learning platform"],
    "adtech": ["adtech", "ad tech", "advertising technology", "programmatic advertising"],
    "healthtech": ["healthtech", "health tech", "healthcare technology", "digital health"],
    "insurance": ["insurance", "insurtech"],
    "banking": ["banking", "bank"],
    "consulting": ["consulting", "consultancy"],
    "staffing": ["staffing", "recruitment agency", "placement agency"],
    "defense": ["defense", "defence", "military"],
    "ecommerce": ["e-commerce", "ecommerce", "online retail"],
    "gaming": ["gaming", "game studio", "video games"],
}
INDUSTRY_TEXT_CHARS = 3000


def industry_pattern(industries: list[str]) -> re.Pattern | None:
    words = []
    for industry in industries or []:
        key = industry.strip().lower()
        words += INDUSTRY_TERMS.get(key) or INDUSTRY_TERMS.get(key.removesuffix(" companies")) or [key]
    return exclusion_pattern(words)


def posting_age_days(posted_at, now: datetime | None = None) -> int | None:
    """Days since the posting went up; None when the source gave no usable date."""
    if not posted_at:
        return None
    try:
        when = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - when).days


def filter_listings(listings: list[dict], terms: list[str], exclude: list[str],
                    avoid_industries: list[str] | None = None,
                    max_age_days: int = MAX_POSTING_AGE_DAYS,
                    preferences: dict | None = None) -> tuple[list[dict], int, int, int]:
    """(kept, excluded_count, off_target_count, too_old_count).

    Excluded: a skipped word in the title, or an avoided industry in the
    title, company or description, or a place or company the user skips
    (`ruled_out`, from the preferences). Off-target also covers RemoteOK jobs that
    are remote only within another country ("USA only"): a job seeker in
    India can't take them. Too old: posted more than max_age_days ago, and
    so most likely filled; a posting without a date is kept.
    """
    excluded_re = exclusion_pattern(exclude)
    industry_re = industry_pattern(avoid_industries or [])
    now = datetime.now(timezone.utc)
    kept, excluded, off_target, too_old = [], 0, 0, 0
    for job in listings:
        title = job.get("title") or ""
        about = f"{title}\n{job.get('company') or ''}\n{(job.get('description') or '')[:INDUSTRY_TEXT_CHARS]}"
        age = posting_age_days(job.get("posted_at"), now)
        if age is not None and age > max_age_days:
            too_old += 1
        elif excluded_re and excluded_re.search(title.lower()):
            excluded += 1
        elif (industry_re and industry_re.search(about.lower())) or ruled_out(job, preferences or {}):
            excluded += 1
        elif job.get("source") == "remoteok" and not remote_open_to_market(job.get("location") or ""):
            off_target += 1
        elif job.get("source") != "remoteok" and not any(role_matches_title(term, title) for term in terms):
            # RemoteOK results are already matched on title and tags server-side
            off_target += 1
        else:
            kept.append(job)
    return kept, excluded, off_target, too_old


# A refinement keeps at most this many of the jobs it already found (the best
# ranked), so refining again and again doesn't grow the list without end
MAX_KEPT_JOBS = 75


def _same(a, b) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def jobs_that_still_fit(jobs: list[dict], before: dict, now: dict, exclude: list[str],
                        previous_order: list[str] | None = None) -> list[dict]:
    """The jobs a refinement keeps from the results it changes.

    Changing what or where to search runs a new search, but the jobs already
    found stay unless the new settings rule them out: a different role
    starts over, and a job goes when it is in a place no longer searched, is
    remote after remote work was turned off, has a skipped word in its
    title, is in an avoided industry, or is now past the age limit. Adding a
    place drops nothing. At most MAX_KEPT_JOBS stay, the best ranked first
    (previous_order: job ids in their last ranking).
    """
    if not _same(now.get("role"), before.get("role")):
        return []
    excluded_re = exclusion_pattern(exclude)
    industry_re = industry_pattern(now.get("avoid_industries") or [])
    places = [p for p in now.get("locations") or [] if p and not is_remote_location(p)]
    removed = [p for p in before.get("locations") or []
               if p and not any(_same(p, q) for q in now.get("locations") or [])]
    removed_city = any(not is_remote_location(p) for p in removed)
    remote_off = now.get("remote_ok") is False or any(is_remote_location(p) for p in removed)
    today = datetime.now(timezone.utc)

    kept = []
    for job in jobs:
        title = job.get("title") or ""
        location = job.get("location") or ""
        about = f"{title}\n{job.get('company') or ''}\n{(job.get('description') or '')[:INDUSTRY_TEXT_CHARS]}"
        age = posting_age_days(job.get("posted_at"), today)
        if age is not None and age > MAX_POSTING_AGE_DAYS:
            continue
        if (excluded_re and excluded_re.search(title.lower())) or (industry_re and industry_re.search(about.lower())):
            continue
        if job.get("remote") or is_remote_text(location):
            if remote_off:
                continue
        elif removed_city and places and not any(location_matches(location, False, p) for p in places):
            continue
        kept.append(job)

    rank = {job_id: i for i, job_id in enumerate(previous_order or [])}
    kept.sort(key=lambda job: rank.get(job.get("id"), len(rank)))
    return kept[:MAX_KEPT_JOBS]


async def job_search_node(state: GraphState) -> dict:
    preferences = state.get("preferences", {})
    plan = state.get("plan") or plan_from_preferences(preferences)
    search_round = state.get("search_round", 0)
    terms = [t for t in plan.get("terms") or [] if t] or [preferences.get("role", "")]
    sources = plan.get("sources") or ["adzuna", "remoteok"]
    pages = max(1, int(plan.get("pages") or 1))
    # The planner may add a nearby city, but not one the user skips
    locations = [loc for loc in plan.get("locations") or [""] if not ruled_out({"location": loc}, preferences)]
    city_locations = [loc for loc in locations if not is_remote_location(loc)]

    # Page 1 of everything first, so a tight budget is spent on breadth.
    budget = MAX_NEW_ADZUNA_CALLS if search_round == 0 else MAX_NEW_ADZUNA_CALLS_BROADENED
    adzuna_calls, fresh_calls = [], 0
    if "adzuna" in sources:
        for page in range(1, pages + 1):
            for term in terms:
                for location in city_locations:
                    cached = is_cached("search_jobs", adzuna_arguments(term, location, RESULTS_PER_CALL, page))
                    if not cached:
                        if fresh_calls >= budget:
                            continue
                        fresh_calls += 1
                    adzuna_calls.append((term, location, page))

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_SEARCHES)

    async def adzuna(term: str, location: str, page: int):
        async with semaphore:
            return await search_adzuna_via_mcp(term, location, results_limit=RESULTS_PER_CALL, page=page)

    async def remoteok(term: str):
        async with semaphore:
            # RemoteOK has no pages; more pages means a longer list
            return await search_remoteok_via_mcp(term, results_limit=RESULTS_PER_CALL * pages)

    # RemoteOK ignores location, so it's one call per term
    remoteok_terms = terms if "remoteok" in sources else []

    # The company index is a local table: every term, place and page, no budget
    company_calls = [
        (term, location, page)
        for page in range(1, pages + 1)
        for term in terms
        for location in locations
    ] if "companies" in sources else []

    async def companies(term: str, location: str, page: int):
        async with semaphore:
            return await search_company_jobs_via_mcp(term, location, results_limit=RESULTS_PER_CALL, page=page)

    logger.info("Round %s: %d Adzuna calls (%d new), RemoteOK terms=%s, %d company index queries",
                search_round, len(adzuna_calls), fresh_calls, remoteok_terms, len(company_calls))

    results = await asyncio.gather(
        *(adzuna(*call) for call in adzuna_calls),
        *(remoteok(term) for term in remoteok_terms),
        *(companies(*call) for call in company_calls),
        return_exceptions=True,
    )

    sources_called = ["adzuna"] * len(adzuna_calls) + ["remoteok"] * len(remoteok_terms) + ["company"] * len(company_calls)
    fetched, failures = [], Counter()
    for source, result in zip(sources_called, results):
        if isinstance(result, Exception):
            failures[source] += 1
            logger.warning("A job board search failed: %r", result)
            continue
        fetched.extend(result)

    unique = _dedupe_listings(fetched)
    kept, excluded, off_target, too_old = filter_listings(unique, terms, plan.get("exclude") or [],
                                                          preferences.get("avoid_industries") or [], preferences=preferences)

    seen = set(state.get("seen_listing_keys") or [])
    new = [job for job in kept if listing_key(job) not in seen]

    return {
        "raw_listings": new,
        "seen_listing_keys": [listing_key(job) for job in new],
        "search_log": [{
            "step": "search",
            "round": search_round,
            "calls": len(adzuna_calls) + len(remoteok_terms) + len(company_calls),
            "failed_calls": sum(failures.values()),
            # The boards that answered none of their calls
            "failed_sources": [s for s, count in failures.items() if count == sources_called.count(s)],
            "fetched": len(unique),
            "excluded": excluded,
            "off_target": off_target,
            "too_old": too_old,
            "max_age_days": MAX_POSTING_AGE_DAYS,
            "new": len(new),
            "new_by_source": dict(Counter(job.get("source") or "other" for job in new).most_common()),
        }],
    }
