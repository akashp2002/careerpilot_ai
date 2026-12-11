"""
Job-board MCP server.

The backend talks to it in-process (see job_board_client.py), so a search
costs no extra Python processes. It is still a standard MCP server: run
`python -m app.mcp_servers.job_board_server` to serve the same tools over
stdio to any other MCP client.
"""

import asyncio
import os
import time

import httpx
from dotenv import load_dotenv
from fastmcp import FastMCP
from rapidfuzz import fuzz

load_dotenv()

APP_ID = os.getenv("ADZUNA_APP_ID")
APP_KEY = os.getenv("ADZUNA_APP_KEY")
COUNTRY = os.getenv("ADZUNA_COUNTRY", "in")

REQUEST_TIMEOUT_SECONDS = 10
# RemoteOK serves its whole feed from one URL and ignores query params, so
# one download is shared by every search term and every user for a while.
REMOTEOK_FEED_TTL_SECONDS = 10 * 60
REMOTEOK_ROLE_MATCH_THRESHOLD = 60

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


async def close_http_client() -> None:
    global _http_client
    if _http_client is not None:
        await _http_client.aclose()
        _http_client = None


@mcp.tool()
async def search_jobs(role: str, location: str, results_limit: int = 10) -> list[dict]:
    """
    Search live job listings via the Adzuna API.

    Args:
        role: Job title or keywords to search for (e.g. "Backend Engineer")
        location: Location to search in (e.g. "Bangalore", "Remote")
        results_limit: Max number of listings to return (default 10)
    """
    url = f"https://api.adzuna.com/v1/api/jobs/{COUNTRY}/search/1"
    params = {
        "app_id": APP_ID,
        "app_key": APP_KEY,
        "title_only": role,
        "where": location,
        "results_per_page": results_limit,
        "content-type": "application/json",
    }

    response = await _http().get(url, params=params)
    response.raise_for_status()
    data = response.json()

    return [
        {
            "id": str(job.get("id", "")),
            "source": "adzuna",
            "title": job.get("title"),
            "company": (job.get("company") or {}).get("display_name"),
            "location": (job.get("location") or {}).get("display_name"),
            "description": job.get("description"),
            "salary_min": job.get("salary_min"),
            "salary_max": job.get("salary_max"),
            "redirect_url": job.get("redirect_url"),
        }
        for job in data.get("results", [])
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
        if fuzz.partial_ratio(role.lower(), title.lower()) < REMOTEOK_ROLE_MATCH_THRESHOLD:
            continue
        matched.append({
            "id": str(job.get("id", "")),
            "source": "remoteok",
            "title": title,
            "company": job.get("company"),
            "location": job.get("location") or "Remote",
            "description": job.get("description", ""),
            "salary_min": job.get("salary_min") or None,
            "salary_max": job.get("salary_max") or None,
            "redirect_url": job.get("url") or job.get("apply_url", ""),
        })
        if len(matched) >= results_limit:
            break

    return matched


if __name__ == "__main__":
    mcp.run()
