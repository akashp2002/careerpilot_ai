"""
Which listings are worth the model's time.

A search often finds more jobs than the analysis step may read, so this puts
them in order first. It calls no AI provider: rules read each posting (skills
from the taxonomy, years asked for, level) and the app's own ranker scores
that against the candidate. It's a rough version of the final score, made
before the model has read anything, and only decides what gets read.
"""

import logging

from app.core.job_analyzer import rules_analysis
from app.core.matcher import score_jobs

logger = logging.getLogger(__name__)

# Places kept for the best of each source, so Adzuna's short descriptions
# don't lose every place to full postings from company careers pages
MIN_PER_SOURCE = 3


def quick_order(profile: dict, listings: list[dict], preferences: dict) -> list[dict]:
    """The listings, best fit first (and after them, any missing a skill the
    user insists on). Any the ranker leaves out (pay below the
    minimum) come last: they're read only if there's room."""
    # Numbered, since ids come from several job boards
    analyzed = [{**rules_analysis(job).model_dump(), "id": str(i)} for i, job in enumerate(listings)]
    order = [int(job["id"]) for job in score_jobs(profile, analyzed, preferences)]
    placed = set(order)
    order += [i for i in range(len(listings)) if i not in placed]
    return [listings[i] for i in order]


def pick(ordered: list[dict], limit: int) -> tuple[list[dict], list[dict]]:
    """(the jobs to read, the rest), both in the order given."""
    by_source: dict[str, list[int]] = {}
    for i, job in enumerate(ordered):
        by_source.setdefault(job.get("source") or "", []).append(i)
    reserved = sorted(i for places in by_source.values() for i in places[:MIN_PER_SOURCE])[:limit]
    others = [i for i in range(len(ordered)) if i not in set(reserved)]
    chosen = {*reserved, *others[:limit - len(reserved)]}
    return ([job for i, job in enumerate(ordered) if i in chosen],
            [job for i, job in enumerate(ordered) if i not in chosen])


def shortlist(profile: dict, listings: list[dict], preferences: dict, limit: int) -> tuple[list[dict], list[dict]]:
    """(the jobs to read now, the ones left for later), best fit first."""
    if len(listings) <= limit:
        return listings, []
    try:
        ordered = quick_order(profile, listings, preferences)
    except Exception:
        # A search shouldn't fail over the order its jobs are read in
        logger.exception("Couldn't order %d listings; reading them as they came", len(listings))
        ordered = listings
    return pick(ordered, limit)
