"""
Company job-board index: jobs from companies' own careers boards.

Many companies host their careers page on Greenhouse, Lever or Ashby, and
each offers a public API meant for showing those jobs elsewhere. Once a day
this fetches every board in app/data/company_boards.json, keeps the jobs
open to the app's market (see job_locations.py) and replaces that board's
rows in the company_jobs table. Searches then query the table, so they cost
no API calls and get full job descriptions with direct apply links.

A board that fails to fetch keeps its previous jobs, and the failure is
recorded in company_board_sync.

Run once by hand:  python -m app.ingestion.company_boards
"""

import asyncio
import html
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import delete, func, select

from app.core.database import AsyncSessionLocal
from app.core.job_locations import open_to_market
from app.mcp_servers.job_board_server import clean_description, normalized_title
from app.models.db_models import CompanyBoardSync, CompanyJob

logger = logging.getLogger(__name__)

BOARDS_FILE = Path(__file__).resolve().parent.parent / "data" / "company_boards.json"
SYNC_INTERVAL_HOURS = float(os.getenv("COMPANY_BOARD_SYNC_HOURS", "24"))
FIRST_SYNC_DELAY_SECONDS = 60      # let the app finish starting up first
MAX_CONCURRENT_BOARDS = 4
REQUEST_TIMEOUT_SECONDS = 30
RETRY_DELAY_SECONDS = 5
USER_AGENT = "CareerPilotAI/1.0 (job search assistant)"
# Company postings often open with a long "About us"; keep enough to reach
# the requirements (the analyzer picks those out, see job_analyzer.py)
MAX_STORED_DESCRIPTION_CHARS = 8000

API_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
}


def load_boards() -> list[dict]:
    return json.loads(BOARDS_FILE.read_text(encoding="utf-8"))


def _parse_time(value) -> datetime | None:
    """ISO strings or epoch milliseconds, as naive UTC."""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).replace(tzinfo=None)
        if isinstance(value, str) and value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _yearly(amount, interval: str | None) -> float | None:
    if not isinstance(amount, (int, float)) or amount <= 0:
        return None
    interval = (interval or "").lower()
    if "month" in interval:
        return float(amount) * 12
    if "year" in interval or "annual" in interval or not interval:
        return float(amount)
    return None  # hourly and similar aren't comparable


def parse_greenhouse(job: dict, board: dict) -> dict:
    location = (job.get("location") or {}).get("name") or ""
    offices = ", ".join(o.get("name") or "" for o in job.get("offices") or [] if o.get("name"))
    if offices and offices.lower() not in location.lower():
        location = f"{location} ({offices})" if location else offices
    return {
        "job_id": job.get("id"),
        "title": job.get("title") or "",
        "location": location,
        "is_remote": "remote" in location.lower(),
        "country": None,
        # Greenhouse sends the HTML escaped
        "description": clean_description(html.unescape(job.get("content") or ""), MAX_STORED_DESCRIPTION_CHARS),
        "url": job.get("absolute_url") or "",
        "posted_at": _parse_time(job.get("first_published") or job.get("updated_at")),
        "salary": (None, None, None),
    }


def parse_lever(job: dict, board: dict) -> dict:
    categories = job.get("categories") or {}
    locations = [categories.get("location") or "", *(categories.get("allLocations") or [])]
    location = ", ".join(dict.fromkeys(loc for loc in locations if loc))
    sections = [job.get("descriptionPlain") or ""]
    for item in job.get("lists") or []:
        sections.append(f"{item.get('text') or ''}\n{clean_description(item.get('content') or '')}")
    salary = job.get("salaryRange") or {}
    interval = salary.get("interval")
    return {
        "job_id": job.get("id"),
        "title": job.get("text") or "",
        "location": location,
        "is_remote": job.get("workplaceType") == "remote",
        "country": job.get("country"),
        "description": clean_description("\n".join(sections), MAX_STORED_DESCRIPTION_CHARS),
        "url": job.get("hostedUrl") or job.get("applyUrl") or "",
        "posted_at": _parse_time(job.get("createdAt")),
        "salary": (_yearly(salary.get("min"), interval), _yearly(salary.get("max"), interval), salary.get("currency")),
    }


def _ashby_salary(compensation: dict | None) -> tuple:
    for tier in (compensation or {}).get("compensationTiers") or []:
        for part in tier.get("components") or []:
            if (part.get("compensationType") or "").lower() == "salary":
                interval = part.get("interval")
                return (_yearly(part.get("minValue"), interval), _yearly(part.get("maxValue"), interval),
                        part.get("currencyCode"))
    return (None, None, None)


def parse_ashby(job: dict, board: dict) -> dict:
    locations = [job.get("location") or "", *((s or {}).get("location") or "" for s in job.get("secondaryLocations") or [])]
    location = ", ".join(dict.fromkeys(loc for loc in locations if loc))
    remote = bool(job.get("isRemote")) or (job.get("workplaceType") or "").lower() == "remote"
    return {
        "job_id": job.get("id"),
        "title": job.get("title") or "",
        "location": location,
        "is_remote": remote,
        "country": None,
        "description": clean_description(job.get("descriptionPlain") or job.get("descriptionHtml") or "",
                                         MAX_STORED_DESCRIPTION_CHARS),
        "url": job.get("jobUrl") or job.get("applyUrl") or "",
        "posted_at": _parse_time(job.get("publishedAt")),
        "salary": _ashby_salary(job.get("compensation")),
    }


PARSERS = {"greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby}


def jobs_from_response(ats: str, data) -> list[dict]:
    if ats == "lever":
        return data if isinstance(data, list) else []
    jobs = (data or {}).get("jobs") if isinstance(data, dict) else None
    if ats == "ashby":
        jobs = [j for j in jobs or [] if j.get("isListed", True)]
    return jobs or []


def to_rows(ats: str, board: dict, raw_jobs: list[dict]) -> list[dict]:
    """Normalized rows for the jobs open to the market."""
    rows, now = [], datetime.utcnow()
    for raw in raw_jobs:
        try:
            job = PARSERS[ats](raw, board)
        except Exception as e:  # one odd posting shouldn't drop the board
            logger.debug("Skipping a %s posting from %s: %r", ats, board["slug"], e)
            continue
        if not job["job_id"] or not job["title"] or not job["url"]:
            continue
        if not open_to_market(job["location"], job["is_remote"], job["country"]):
            continue
        salary_min, salary_max, currency = job["salary"]
        rows.append({
            "id": f"{ats}-{board['slug']}-{job['job_id']}"[:200],
            "ats": ats,
            "board": board["slug"],
            "company": board["name"],
            "title": job["title"][:300],
            "title_norm": normalized_title(job["title"])[:400],
            "location": job["location"][:500] or ("Remote" if job["is_remote"] else ""),
            "is_remote": job["is_remote"],
            "description": job["description"],
            "url": job["url"][:1000],
            "salary_min": salary_min,
            "salary_max": salary_max,
            "salary_currency": (currency or None) and str(currency)[:3].upper(),
            "posted_at": job["posted_at"],
            "fetched_at": now,
        })
    # Some boards list the same posting twice
    return list({row["id"]: row for row in rows}.values())


async def fetch_board(client: httpx.AsyncClient, board: dict) -> list[dict]:
    url = API_URLS[board["ats"]].format(slug=board["slug"])
    for attempt in range(2):
        try:
            response = await client.get(url)
            if response.status_code < 500 or attempt:
                break
        except httpx.TransportError:
            if attempt:
                raise
        await asyncio.sleep(RETRY_DELAY_SECONDS)  # one retry for a server error or timeout
    response.raise_for_status()
    return jobs_from_response(board["ats"], response.json())


async def sync_board(client: httpx.AsyncClient, board: dict) -> dict:
    key = f"{board['ats']}:{board['slug']}"
    now = datetime.utcnow()
    try:
        raw_jobs = await fetch_board(client, board)
        rows = to_rows(board["ats"], board, raw_jobs)
        error = None
    except Exception as e:
        raw_jobs, rows = [], None
        error = f"{type(e).__name__}: {str(e)[:200]}"
        logger.warning("Company board %s failed: %s", key, error)

    async with AsyncSessionLocal() as session:
        if rows is not None:
            await session.execute(delete(CompanyJob).where(CompanyJob.ats == board["ats"],
                                                           CompanyJob.board == board["slug"]))
            session.add_all(CompanyJob(**row) for row in rows)
        status = await session.get(CompanyBoardSync, key) or CompanyBoardSync(board_key=key, company=board["name"])
        status.company = board["name"]
        status.last_attempt_at = now
        status.last_error = error
        if rows is not None:
            status.last_success_at = now
            status.jobs_listed = len(raw_jobs)
            status.jobs_kept = len(rows)
        session.add(status)
        await session.commit()

    return {"board": key, "listed": len(raw_jobs), "kept": len(rows or []), "error": error}


async def sync_all(boards: list[dict] | None = None) -> dict:
    boards = boards if boards is not None else load_boards()
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_BOARDS)
    started = datetime.utcnow()

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}) as client:
        async def one(board):
            async with semaphore:
                return await sync_board(client, board)
        results = await asyncio.gather(*(one(b) for b in boards))

    summary = {
        "boards": len(results),
        "failed": sum(1 for r in results if r["error"]),
        "jobs_kept": sum(r["kept"] for r in results),
        "seconds": round((datetime.utcnow() - started).total_seconds(), 1),
    }
    logger.info("Company boards synced: %s", summary)
    return summary


async def last_sync_time() -> datetime | None:
    async with AsyncSessionLocal() as session:
        return await session.scalar(select(func.max(CompanyBoardSync.last_success_at)))


async def sync_loop() -> None:
    """Keeps the index fresh: syncs when the last sync is older than the interval.

    Checked hourly, so restarts (every deploy) don't trigger a full re-sync.
    """
    await asyncio.sleep(FIRST_SYNC_DELAY_SECONDS)
    while True:
        try:
            last = await last_sync_time()
            if last is None or (datetime.utcnow() - last).total_seconds() > SYNC_INTERVAL_HOURS * 3600:
                await sync_all()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Company board sync failed")
        await asyncio.sleep(3600)


if __name__ == "__main__":
    import sys

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    from app.core.logging_config import configure_logging

    configure_logging()
    print(asyncio.run(sync_all()))
