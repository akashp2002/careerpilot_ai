"""
Why a search round found too few good matches, and what to do about it.

Everything here is counted from what earlier steps recorded: the model read
each posting, the ranker compared it with the resume, the search logged what
the job boards returned. No AI call is made, so the reason is never invented
and the same results always give the same one.

  board_failed    a job board answered none of its calls   -> ask it again
  too_senior      most misses want more experience         -> skip titles of that level
  other_language  most misses use a language they don't    -> name their own in a title
                  know
  few_jobs        little was found at all                  -> search wider
  unclear         nothing stands out                       -> search wider

A reason already acted on in this search isn't picked again: if skipping lead
roles didn't help, doing it twice won't.
"""

import re
from collections import Counter

from app.agents.job_search import is_remote_location
from app.core.matcher import ENOUGH_YEARS, SENIORITY_GAP, Candidate, meets_salary_requirement
from app.core.must_haves import MISSING
from app.core.stacks import stacks_in_title

# A reason is the main one when it covers this share of the jobs that missed
MAIN_REASON_SHARE = 0.4
MIN_JOBS_FOR_A_REASON = 3
# Fewer jobs than this, with none left to read: there wasn't much to choose from
FEW_JOBS = 15
GOOD_TIERS = ("strong", "good")

_SENIOR_WORDS = ["senior", "sr"]
_LEAD_WORDS = ["lead", "staff", "principal", "head", "director", "architect"]
_LANGUAGE_TITLES = {"C/C++": "C++"}


def _title_words(job: dict) -> set[str]:
    return set(re.findall(r"[a-z]+", (job.get("title") or "").lower()))


def _far_above(job: dict) -> bool:
    return (job.get("ranking_signals") or {}).get("seniority", 1) < SENIORITY_GAP


def is_too_senior(job: dict) -> bool:
    if _far_above(job):
        return True
    # Only when the posting states the years: "not stated" isn't a mismatch
    years_fit = (job.get("ranking_signals") or {}).get("experience", 1)
    return bool(job.get("min_experience_years")) and years_fit < ENOUGH_YEARS


def reasons_missed(ranked: list[dict]) -> dict:
    """How many jobs missed, and for what. A job can count for several reasons."""
    missed = [job for job in ranked if job.get("match_tier") not in GOOD_TIERS]
    signals = [job.get("ranking_signals") or {} for job in missed]
    return {
        "missed": len(missed),
        "too_senior": sum(is_too_senior(job) for job in missed),
        "other_language": sum(s.get("stack") == 0 for s in signals),
        "little_detail": sum(bool(s.get("no_details")) for s in signals),
    }


def only_missing(ranked: list[dict]) -> Counter:
    """Must-have skill -> the good matches it alone keeps out."""
    out = Counter()
    for job in ranked:
        missing = [check["name"] for check in job.get("must_haves") or [] if check["state"] == MISSING]
        if job.get("match_tier") in GOOD_TIERS and len(missing) == 1:
            out[missing[0]] += 1
    return out


def titles_to_skip(ranked: list[dict]) -> list[str]:
    """Level words in the titles of jobs far above the candidate.

    Only words actually seen, and not ones in the title of a job that fits.
    "Senior Staff Engineer" is above a mid-level candidate for its "staff", so
    "senior" is skipped only when a title with no higher level was too much."""
    above = [_title_words(job) for job in ranked if _far_above(job)]
    fits = set().union(*(_title_words(job) for job in ranked if job.get("match_tier") in GOOD_TIERS))
    seen = Counter(word for words in above for word in words)
    skip = [w for w in _LEAD_WORDS if seen[w]]
    if any(words & set(_SENIOR_WORDS) and not words & set(_LEAD_WORDS) for words in above):
        skip = [w for w in _SENIOR_WORDS if seen[w]] + skip
    return [w for w in skip if w not in fits]


def language_title(profile: dict, preferences: dict, terms: list[str]) -> str | None:
    """ "Python Developer" for a Python candidate, unless a search names it already."""
    stacks = Candidate(profile, preferences).stacks
    if not stacks.wants_developer_jobs or not stacks.main:
        return None
    if any(stacks_in_title(term) & stacks.main for term in terms):
        return None
    language = sorted(stacks.main)[0]
    return f"{_LANGUAGE_TITLES.get(language, language)} Developer"


def diagnose(state: dict, tried: set[str]) -> dict:
    """{"problem", "counts"}, plus what its fix needs: "skip_titles" or "add_title"."""
    ranked = state.get("ranked_jobs") or []
    plan = state.get("plan") or {}
    preferences = state.get("preferences") or {}
    log = state.get("search_log") or []
    search = next((e for e in reversed(log) if e.get("step") == "search"), {})
    counts = reasons_missed(ranked)

    failed = search.get("failed_sources") or []
    if failed and "board_failed" not in tried:
        return {"problem": "board_failed", "counts": counts, "failed_sources": failed}

    enough = max(MIN_JOBS_FOR_A_REASON, MAIN_REASON_SHARE * counts["missed"])
    fixes = {}
    if counts["too_senior"] >= enough and "too_senior" not in tried:
        wanted = {w for title in [preferences.get("role") or "", *(plan.get("terms") or [])] for w in title.lower().split()}
        if preferences.get("seniority") == "senior":
            wanted |= set(_SENIOR_WORDS)
        words = [w for w in titles_to_skip(ranked) if w not in wanted and w not in (plan.get("exclude") or [])]
        if words:
            fixes["too_senior"] = {"skip_titles": words}
    if counts["other_language"] >= enough and "other_language" not in tried:
        title = language_title(state.get("candidate_profile") or {}, preferences, plan.get("terms") or [])
        if title:
            fixes["other_language"] = {"add_title": title}
    if fixes:
        problem = max(fixes, key=lambda name: counts[name])
        return {"problem": problem, "counts": counts, **fixes[problem]}

    few = len(ranked) < FEW_JOBS and not state.get("pending_listings")
    return {"problem": "few_jobs" if few else "unclear", "counts": counts}


def suggestions(state: dict) -> list[dict]:
    """What only the user can change, for a search that ended short.

    Each has a text to show and, when one click can do it, the request to send."""
    preferences = state.get("preferences") or {}
    out = []
    if "Remote" not in ((state.get("plan") or {}).get("locations") or []):
        out.append({"text": "Include remote jobs", "request": "include remote jobs too"})
    for skill, jobs in only_missing(state.get("ranked_jobs") or []).most_common(1):
        out.append({"text": f"Don't insist on {skill} ({jobs} more good match{'es' if jobs != 1 else ''})",
                    "request": f"{skill} is no longer a must-have skill"})
    hidden = sum(not meets_salary_requirement(job, preferences) for job in state.get("analyzed_jobs") or [])
    if preferences.get("salary_min") and hidden > 0:
        out.append({"text": f"Remove the minimum salary (it hides {hidden} job{'s' if hidden != 1 else ''})",
                    "request": "no minimum salary"})
    # Someone who wants only remote jobs has no use for another city
    in_a_city = any(not is_remote_location(place) for place in preferences.get("locations") or [])
    out.append({"text": "Add another city" if in_a_city else "Try another job title", "request": None})
    return out
