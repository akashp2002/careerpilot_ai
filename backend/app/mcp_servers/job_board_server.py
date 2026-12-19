"""
Job-board MCP server.

The backend talks to it in-process (see job_board_client.py), so a search
costs no extra Python processes. It is still a standard MCP server: run
`python -m app.mcp_servers.job_board_server` to serve the same tools over
stdio to any other MCP client.
"""

import asyncio
import html
import os
import re
import time
from collections import deque

import httpx
from dotenv import load_dotenv
from fastmcp import FastMCP
from sqlalchemy import or_, select

from app.core.currency import REMOTEOK_CURRENCY, currency_for_adzuna_country
from app.core.database import AsyncSessionLocal
from app.core.job_analyzer import analysis_excerpt
from app.core.job_locations import location_matches
from app.core.must_haves import read_posting
from app.models.db_models import CompanyJob

load_dotenv()

APP_ID = os.getenv("ADZUNA_APP_ID")
APP_KEY = os.getenv("ADZUNA_APP_KEY")
COUNTRY = os.getenv("ADZUNA_COUNTRY", "in")

REQUEST_TIMEOUT_SECONDS = 10
# RemoteOK serves its whole feed from one URL and ignores query params, so
# one download is shared by every search term and every user for a while.
REMOTEOK_FEED_TTL_SECONDS = 10 * 60
# Long descriptions only add LLM tokens; the requirements are near the top.
MAX_DESCRIPTION_CHARS = 3000
MAX_ADZUNA_PAGE = 5
# Job boards keep postings listed long after they're filled: older ones
# aren't asked for, and the search drops any that still come back
MAX_POSTING_AGE_DAYS = int(os.getenv("MAX_POSTING_AGE_DAYS", "60"))

_BLOCK_TAGS = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|li)\b[^>]*>", re.IGNORECASE)
_ANY_TAG = re.compile(r"<[^>]+>")

mcp = FastMCP("job-board-server")

_http_client: httpx.AsyncClient | None = None
_remoteok_feed: tuple[float, list[dict]] | None = None
_remoteok_lock = asyncio.Lock()


def _http() -> httpx.AsyncClient:
    """One pooled HTTP client, so repeated calls reuse TLS connections."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": "CareerPilotAI/1.0"},
        )
    return _http_client


def clean_description(text: str | None, max_chars: int | None = MAX_DESCRIPTION_CHARS) -> str:
    """Plain text from a listing description.

    RemoteOK descriptions are HTML and Adzuna's contain HTML entities;
    markup wastes LLM tokens and makes skills harder to extract.
    """
    if not text:
        return ""
    text = _BLOCK_TAGS.sub("\n", text)
    text = _ANY_TAG.sub(" ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    return text[:max_chars]


# Job-title words that mean the same thing for matching purposes.
_ROLE_NOUNS = {"developer", "engineer", "programmer", "dev", "swe"}
# Words that say nothing about which role it is.
_IGNORED_ROLE_WORDS = {"senior", "sr", "junior", "jr", "lead", "staff", "principal", "the", "a", "an", "and", "of", "for", "-", "/"}
# Title words that make it a different job ("Backend Support Engineer" isn't
# a "Backend Engineer"); a title with one only matches a role that has it.
_FUNCTION_WORDS = {"support", "sales", "presales", "solutions", "success", "recruiter",
                   "recruiting", "marketing", "helpdesk"}
_SPELLINGS = [
    (r"back[\s-]+end", "backend"),
    (r"front[\s-]+end", "frontend"),
    (r"full[\s-]+stack", "fullstack"),
    (r"\bml\b", "machine learning"),
    (r"\bai/ml\b", "ai machine learning"),
    (r"pre[\s-]+sales", "presales"),
]


def _words(text: str) -> set[str]:
    text = (text or "").lower()
    for pattern, replacement in _SPELLINGS:
        text = re.sub(pattern, replacement, text)
    return set(re.findall(r"[a-z0-9+#]+(?:\.[a-z0-9]+)?", text))


def normalized_title(title: str) -> str:
    """Title words, spelled one way, padded so " word " matches whole words."""
    return " " + " ".join(sorted(_words(title))) + " "


def role_key_words(role: str) -> set[str]:
    """The words of a role that a matching title must contain."""
    return _words(role) - _IGNORED_ROLE_WORDS - _ROLE_NOUNS


def role_matches_title(role: str, title: str, tags: list[str] | None = None) -> bool:
    """Whether a RemoteOK job is the role being searched for.

    Every meaningful word of the role must appear in the title (or, for
    skill words, the job's tags), and if the role names a developer/
    engineer-type noun, the title must too. Fuzzy character matching was
    used before and matched "Python Developer" to "Sales Development
    Representative" and "Backend Engineer" to "Enterprise Sales Engineer".
    """
    role_words = _words(role) - _IGNORED_ROLE_WORDS
    title_words = _words(title)
    tag_words = set().union(*(_words(tag) for tag in tags or []))

    key_words = role_words - _ROLE_NOUNS
    if not key_words <= (title_words | tag_words):
        return False
    if role_words & _ROLE_NOUNS and not title_words & _ROLE_NOUNS:
        return False
    if (title_words & _FUNCTION_WORDS) - role_words:
        return False
    return bool(role_words)


def _listing_id(source: str, raw_id) -> str:
    # Prefixed with the source: Adzuna and RemoteOK ids are independent
    # numbers, and the UI and explanations are keyed by id.
    return f"{source}-{raw_id}"


async def close_http_client() -> None:
    global _http_client
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None


class AdzunaError(RuntimeError):
    """An Adzuna failure whose message never includes the request URL."""


class CallPacer:
    """Spreads calls out so no more than `limit` start in any `window` seconds.

    A call over the limit waits for its turn; one that would wait longer than
    `max_wait` is refused, so a busy moment can't hold a search up for long.
    """

    def __init__(self, limit: int, window: float = 60, max_wait: float = 30):
        self.window, self.max_wait = window, max_wait
        self._starts: deque[float] = deque(maxlen=max(1, limit))  # the last `limit` calls

    def reserve(self, now: float) -> float | None:
        """Seconds to wait before calling; None when that's too long."""
        full = len(self._starts) == self._starts.maxlen
        start = max(now, self._starts[0] + self.window) if full else now
        if start - now > self.max_wait:
            return None
        self._starts.append(start)
        return start - now


# Adzuna refuses calls over its per-minute limit (25 on the free plan)
_adzuna_pacer = CallPacer(int(os.getenv("ADZUNA_CALLS_PER_MINUTE", "25")))


@mcp.tool()
async def search_jobs(role: str, location: str, results_limit: int = 10, page: int = 1) -> list[dict]:
    """
    Search live job listings via the Adzuna API.

    Args:
        role: Job title or keywords to search for (e.g. "Backend Engineer")
        location: Location to search in (e.g. "Bangalore")
        results_limit: Max number of listings to return (default 10)
        page: Results page, from 1 (default 1)
    """
    page = min(max(int(page), 1), MAX_ADZUNA_PAGE)
    url = f"https://api.adzuna.com/v1/api/jobs/{COUNTRY}/search/{page}"
    params = {
        "app_id": APP_ID,
        "app_key": APP_KEY,
        "title_only": role,
        "where": location,
        "results_per_page": results_limit,
        "max_days_old": MAX_POSTING_AGE_DAYS,
        "content-type": "application/json",
    }

    # Errors are re-raised without the request URL: it carries app_key, and
    # httpx puts the URL in its exception messages, which end up in logs.
    wait = _adzuna_pacer.reserve(time.monotonic())
    if wait is None:
        raise AdzunaError("Adzuna call skipped: too many searches at once")
    if wait:
        await asyncio.sleep(wait)
    try:
        response = await _http().get(url, params=params)
    except httpx.HTTPError as e:
        raise AdzunaError(f"Adzuna request failed ({type(e).__name__})") from None
    if response.is_error:
        raise AdzunaError(f"Adzuna returned HTTP {response.status_code}")
    data = response.json()

    currency = currency_for_adzuna_country(COUNTRY)
    return [
        {
            "id": _listing_id("adzuna", job.get("id", "")),
            "source": "adzuna",
            "title": job.get("title"),
            "company": (job.get("company") or {}).get("display_name"),
            "location": (job.get("location") or {}).get("display_name"),
            "description": clean_description(job.get("description")),
            "salary_min": job.get("salary_min"),
            "salary_max": job.get("salary_max"),
            "salary_currency": currency,
            "redirect_url": job.get("redirect_url"),
            "posted_at": job.get("created"),
            "remote": False,
        }
        for job in data.get("results", [])
        if job.get("id")
    ]


async def _get_remoteok_feed() -> list[dict]:
    """Returns the RemoteOK feed, downloading it at most once per TTL.

    The lock makes concurrent callers (one per search term) wait for a
    single download instead of each fetching the same feed.
    """
    global _remoteok_feed
    async with _remoteok_lock:
        if _remoteok_feed and time.monotonic() - _remoteok_feed[0] < REMOTEOK_FEED_TTL_SECONDS:
            return _remoteok_feed[1]

        response = await _http().get("https://remoteok.com/api")
        response.raise_for_status()
        data = response.json()

        # First element is API metadata/legal notice, not a job listing
        jobs = data[1:] if data and "legal" in data[0] else data
        _remoteok_feed = (time.monotonic(), jobs)
        return jobs


@mcp.tool()
async def search_remoteok_jobs(role: str, results_limit: int = 10) -> list[dict]:
    """
    Search remote job listings via RemoteOK's public API. RemoteOK is
    remote-only (no location filtering) but returns full, untruncated
    job descriptions unlike Adzuna's 500-char snippets.

    Args:
        role: Job title or keywords to filter for (matched against title)
        results_limit: Max number of listings to return (default 10)
    """
    jobs = await _get_remoteok_feed()

    matched = []
    for job in jobs:
        title = job.get("position", "")
        if not role_matches_title(role, title, job.get("tags")):
            continue
        matched.append({
            "id": _listing_id("remoteok", job.get("id", "")),
            "source": "remoteok",
            "title": title,
            "company": job.get("company"),
            "location": job.get("location") or "Remote",
            "description": clean_description(job.get("description")),
            "posting_skills": read_posting(title, clean_description(job.get("description"), None), whole=True),
            "salary_min": job.get("salary_min") or None,
            "salary_max": job.get("salary_max") or None,
            "salary_currency": REMOTEOK_CURRENCY,
            "redirect_url": job.get("url") or job.get("apply_url", ""),
            "posted_at": job.get("date"),
            "remote": True,
        })
        if len(matched) >= results_limit:
            break

    return matched


# Rows read per query before title and location checks in Python; the
# index holds a few thousand jobs, so this is generous.
MAX_COMPANY_CANDIDATES = 500


@mcp.tool()
async def search_company_jobs(role: str, location: str, results_limit: int = 10, page: int = 1) -> list[dict]:
    """
    Search jobs from companies' own careers boards (Greenhouse, Lever, Ashby),
    indexed daily. Full descriptions and direct apply links.

    Args:
        role: Job title to search for (e.g. "Backend Engineer")
        location: A city, "India", or "Remote" (remote jobs open to India)
        results_limit: Max number of listings to return (default 10)
        page: Results page, from 1 (default 1)
    """
    key_words = sorted(role_key_words(role))
    query = select(CompanyJob)
    if key_words:
        for word in key_words:
            query = query.where(CompanyJob.title_norm.contains(f" {word} "))
    else:  # a bare "Engineer" or "Developer"
        nouns = _words(role) & _ROLE_NOUNS or _ROLE_NOUNS
        query = query.where(or_(*(CompanyJob.title_norm.contains(f" {noun} ") for noun in nouns)))
    query = query.order_by(CompanyJob.posted_at.desc().nulls_last(), CompanyJob.id).limit(MAX_COMPANY_CANDIDATES)

    async with AsyncSessionLocal() as session:
        rows = (await session.scalars(query)).all()

    matched = [
        row for row in rows
        if role_matches_title(role, row.title) and location_matches(row.location, row.is_remote, location)
    ]
    page = max(int(page), 1)
    start = (page - 1) * results_limit
    return [
        {
            "id": row.id,
            "source": "company",
            "title": row.title,
            "company": row.company,
            "location": row.location or ("Remote" if row.is_remote else ""),
            # Same cap as the other sources, starting at the role's details
            "description": analysis_excerpt(row.description, MAX_DESCRIPTION_CHARS),
            "posting_skills": read_posting(row.title, row.description, whole=True),
            "salary_min": row.salary_min,
            "salary_max": row.salary_max,
            "salary_currency": row.salary_currency,
            "redirect_url": row.url,
            "posted_at": row.posted_at.isoformat() if row.posted_at else None,
            "remote": row.is_remote,
        }
        for row in matched[start:start + results_limit]
    ]


if __name__ == "__main__":
    mcp.run()
