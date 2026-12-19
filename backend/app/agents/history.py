"""
What changed between two rounds of review, read from the checkpoint history.

The LangGraph checkpointer keeps every step of a session, so there's no
separate record of "iteration 1" to maintain: the review points are the
checkpoints where the graph is about to run `hitl` (it pauses there), one
per iteration. Comparing two of them shows what the user's refinement or
ratings did: which settings changed, which jobs are new, which dropped out,
and which moved up or down.
"""

from app.agents.runner import graph_config
from app.core.currency import preference_currency
from app.core.matcher import meets_salary_requirement

HISTORY_LIMIT = 120          # checkpoints read; a session writes ~6-14 per iteration
PREFERENCE_FIELDS = ("role", "locations", "remote_ok", "prefer_remote", "salary_min", "seniority",
                     "must_have_skills", "nice_to_have_skills", "exclude", "avoid_industries", "avoid_locations",
                     "avoid_companies", "avoid_skills", "max_experience_years")
MIN_RANK_MOVE = 1


async def review_points(graph, session_id: str) -> dict[int, dict]:
    """{iteration: values} at each point the user reviewed (or is reviewing)."""
    points: dict[int, dict] = {}
    async for snapshot in graph.aget_state_history(graph_config(session_id), limit=HISTORY_LIMIT):
        if tuple(snapshot.next or ()) != ("hitl",) or not snapshot.values:
            continue
        iteration = snapshot.values.get("iteration", 0)
        points.setdefault(iteration, snapshot.values)  # newest first: the latest at that iteration
    return points


def _job_summary(job: dict, rank: int) -> dict:
    return {"id": job.get("id"), "title": job.get("title"), "company": job.get("company"),
            "rank": rank, "tier": job.get("match_tier")}


def _last_feedback(values: dict) -> dict | None:
    for entry in reversed(values.get("search_log") or []):
        if entry.get("step") == "feedback":
            return {"message": entry.get("message") or "", "changed": entry.get("changed") or []}
    return None


def pay_check(before: dict, after: dict) -> dict | None:
    """What a new minimum pay did: how many of the jobs shown before it
    removed, and how many of the jobs shown now it could check. A job that
    doesn't list pay, or lists it in another currency, is kept (see
    meets_salary_requirement)."""
    preferences = after.get("preferences") or {}
    if not preferences.get("salary_min"):
        return None
    currency = preferences.get("salary_currency") or preference_currency()
    shown = after.get("ranked_jobs") or []
    listed = [job for job in shown if job.get("salary_min") is not None or job.get("salary_max") is not None]
    other_currency = sum(1 for job in listed if job.get("salary_currency") and job.get("salary_currency") != currency)
    return {
        "minimum": preferences["salary_min"],
        "below_minimum": sum(1 for job in before.get("ranked_jobs") or []
                             if not meets_salary_requirement(job, preferences)),
        "meeting_minimum": len(listed) - other_currency,
        "not_listing_pay": len(shown) - len(listed),
        "other_currency": other_currency,
    }


def compare(before: dict, after: dict) -> dict:
    old_prefs, new_prefs = before.get("preferences") or {}, after.get("preferences") or {}
    preference_changes = [
        {"field": key, "before": old_prefs.get(key), "after": new_prefs.get(key)}
        for key in PREFERENCE_FIELDS
        if (old_prefs.get(key) or None) != (new_prefs.get(key) or None)
    ]

    old_jobs = {job.get("id"): (rank, job) for rank, job in enumerate(before.get("ranked_jobs") or [], 1)}
    new_jobs = {job.get("id"): (rank, job) for rank, job in enumerate(after.get("ranked_jobs") or [], 1)}
    added = [_job_summary(job, rank) for job_id, (rank, job) in new_jobs.items() if job_id not in old_jobs]
    removed = [_job_summary(job, rank) for job_id, (rank, job) in old_jobs.items() if job_id not in new_jobs]
    moved, unchanged = [], 0
    for job_id, (rank, job) in new_jobs.items():
        if job_id not in old_jobs:
            continue
        old_rank, old_job = old_jobs[job_id]
        if abs(old_rank - rank) >= MIN_RANK_MOVE or old_job.get("match_tier") != job.get("match_tier"):
            moved.append({**_job_summary(job, rank), "previous_rank": old_rank,
                          "previous_tier": old_job.get("match_tier")})
        else:
            unchanged += 1
    moved.sort(key=lambda m: m["rank"] - m["previous_rank"])  # biggest climbs first

    return {
        "from_iteration": before.get("iteration", 0),
        "to_iteration": after.get("iteration", 0),
        "feedback": _last_feedback(after),
        "preference_changes": preference_changes,
        "added": added,
        "removed": removed,
        "moved": moved,
        "unchanged": unchanged,
        # A pay change often removes nothing (most postings don't list pay),
        # so say what it checked
        "pay": pay_check(before, after) if any(c["field"] == "salary_min" for c in preference_changes) else None,
    }


async def iteration_changes(graph, session_id: str, from_iteration: int | None = None,
                            to_iteration: int | None = None) -> dict:
    """The iterations reviewed, and a comparison of two of them (by default
    the last two); `comparison` is None with fewer than two."""
    points = await review_points(graph, session_id)
    iterations = sorted(points)
    result = {"iterations": iterations, "comparison": None}
    if len(iterations) < 2:
        return result
    to_iteration = iterations[-1] if to_iteration is None else to_iteration
    if from_iteration is None:
        earlier = [i for i in iterations if i < to_iteration]
        from_iteration = earlier[-1] if earlier else None
    if from_iteration not in points or to_iteration not in points:
        return result
    result["comparison"] = compare(points[from_iteration], points[to_iteration])
    return result
