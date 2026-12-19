"""
What a user doesn't want, and what to do about it.

A thumbs down alone can't say what was wrong: "not this Python job" may mean
"not in Hyderabad". So the card asks why, and each reason leads to a setting
the user can keep for this search or for every search:

  avoid_locations, avoid_companies   jobs there aren't shown
  max_experience_years               nor are jobs that ask for more
  avoid_skills                       jobs that need one rank lower
  avoid_industries, salary_min       settings a search already had

This module has the rules, with no database or AI call. The saved ones are in
user_preferences (app/api/preferences.py).
"""

import re

from app.core.currency import preference_currency
from app.core.job_locations import is_remote_text, location_matches, place_key
from app.core.must_haves import implied_by
from app.core.skills import normalize_skill

# Why a job was passed on. Only the first two say anything about jobs like it
NOT_A_MATCH, WRONG_TECHNOLOGY, APPLIED = "not_a_match", "wrong_technology", "applied"
REASONS = {
    NOT_A_MATCH: "not a good match",
    WRONG_TECHNOLOGY: "wrong technology",
    "pay": "pay too low",
    "location": "wrong location",
    "experience": "asks for too much experience",
    "company": "the company",
    "industry": "the industry",
    APPLIED: "already applied",
}

# A saved preference's kind -> the search setting it becomes
LIST_KINDS = {"avoid_location": "avoid_locations", "avoid_company": "avoid_companies",
              "avoid_skill": "avoid_skills", "avoid_industry": "avoid_industries"}
_KIND_OF_REASON = {"pay": "salary_min", "location": "avoid_location", "experience": "max_experience",
                   "company": "avoid_company", "industry": "avoid_industry", WRONG_TECHNOLOGY: "avoid_skill"}

_COMPANY_ENDINGS = re.compile(
    r"\b(?:private|pvt|limited|ltd|incorporated|inc|llc|llp|gmbh|corp|corporation|plc)\b\.?", re.IGNORECASE)
_OR = re.compile(r"\s+or\s+", re.IGNORECASE)


def company_key(name: str | None) -> str:
    """"Acme Technologies Pvt. Ltd." and "acme technologies" are one company."""
    return " ".join(re.sub(r"[^\w&+]+", " ", _COMPANY_ENDINGS.sub(" ", name or "")).lower().split())


def job_places(job: dict) -> list[str]:
    """The cities a job is in; none if it's remote or doesn't say."""
    location = job.get("location") or ""
    if job.get("remote") or is_remote_text(location):
        return []
    return [place for place in place_key(location).split("+") if place]


def _same_place(place: str, other: str) -> bool:
    return location_matches(place, False, other)


def _canonical(skill: str) -> str:
    return (normalize_skill(skill) or skill.strip()).lower()


def needs_skill(job: dict, skill: str) -> bool:
    """The job requires it, or something that can't be used without it.
    "Java or Python" doesn't need either."""
    wanted = {_canonical(skill), *(s.lower() for s in implied_by(normalize_skill(skill) or skill))}
    return any(_canonical(required) in wanted for required in job.get("required_skills") or [])


def ruled_out(job: dict, preferences: dict) -> bool:
    """The job is one the user doesn't want to see. What a posting doesn't
    say isn't held against it, and a job in several cities stays while one is fine."""
    companies = preferences.get("avoid_companies")
    if companies and company_key(job.get("company")) in {company_key(c) for c in companies}:
        return True
    avoided = preferences.get("avoid_locations")
    places = job_places(job) if avoided else []
    if places and all(any(_same_place(place, other) for other in avoided) for place in places):
        return True
    most, asked = preferences.get("max_experience_years"), job.get("min_experience_years")
    return most is not None and asked is not None and asked > most


def avoided_skill(job: dict, preferences: dict) -> str | None:
    return next((s for s in preferences.get("avoid_skills") or [] if needs_skill(job, s)), None)


# ── What the card offers after a reason ───────────────────────────────────────

def offer_for(reason: str | None, job: dict, preferences: dict) -> dict | None:
    """The setting that would keep such jobs away, for the user to accept:
    {kind, options or value, this_search}. Nothing is applied by itself."""
    kind = _KIND_OF_REASON.get(reason or "")
    if kind is None:
        return None
    offer: dict = {"kind": kind, "options": [], "value": None, "currency": None, "this_search": True}
    if kind == "avoid_location":
        offer["options"] = [place.title() for place in job_places(job)]
        # Skipping the only place searched would leave nothing
        offer["this_search"] = all(places_left(preferences, [place]) for place in offer["options"])
    elif kind == "avoid_company":
        offer["options"] = [job["company"]] if company_key(job.get("company")) else []
    elif kind == "avoid_skill":
        parts = [p.strip() for s in job.get("required_skills") or [] for p in _OR.split(s)]
        offer["options"] = list(dict.fromkeys(normalize_skill(p) or p for p in parts if p))
    elif kind == "avoid_industry":
        from app.agents.job_search import INDUSTRY_TERMS, industry_pattern

        text = f"{job.get('title') or ''}\n{job.get('company') or ''}\n{job.get('description') or ''}".lower()
        offer["options"] = sorted(INDUSTRY_TERMS, key=lambda name: (not industry_pattern([name]).search(text), name))
    elif kind == "salary_min":
        currency = preferences.get("salary_currency") or preference_currency()
        offer["currency"] = currency
        pay = job.get("salary_max") or job.get("salary_min")
        if pay and (job.get("salary_currency") or currency) == currency:
            step = 100_000 if currency == "INR" else 5_000
            offer["value"] = int(pay // step + 1) * step
    elif job.get("min_experience_years"):
        offer["value"] = job["min_experience_years"] - 1
    if kind in LIST_KINDS and not offer["options"]:
        return None
    return offer


def places_left(preferences: dict, avoided: list[str]) -> bool:
    """Something is still searched once these places are skipped."""
    places = [p for p in preferences.get("locations") or [] if p and not is_remote_text(p)]
    return (not places or bool(preferences.get("remote_ok"))
            or any(not any(_same_place(p, a) for a in avoided) for p in places))


# ── Saved preferences in a search ─────────────────────────────────────────────

def _named(term: str, text: str) -> bool:
    return bool(term) and re.search(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])", text) is not None


def _asked_for(kind: str, value: str, search: dict, text: str) -> bool:
    """This search asks for the very thing a saved preference skips."""
    if kind == "avoid_location":
        return any(_same_place(p, value) for p in search.get("locations") or [])
    if kind == "avoid_skill":
        wanted = [*(search.get("must_have_skills") or []), *(search.get("nice_to_have_skills") or [])]
        return _canonical(value) in {_canonical(s) for s in wanted} or _named(value, text)
    return _named(company_key(value) if kind == "avoid_company" else value, text)


def with_saved(search: dict, saved: list[dict]) -> dict:
    """The search settings with the user's saved preferences added.

    What they ask for now comes first: "jobs in Hyderabad" finds them even if
    Hyderabad is normally skipped, and a pay given now replaces the saved one.
    The ones used are listed under `remembered`, so the results can say so."""
    out, used = dict(search), []
    text = f"{search.get('role') or ''}\n{search.get('query') or ''}".lower()
    for item in saved:
        kind, value = item["kind"], item["value"]
        if kind in LIST_KINDS:
            field = LIST_KINDS[kind]
            current = out.get(field) or []
            if _asked_for(kind, value, search, text):
                continue
            if value.lower() not in {v.lower() for v in current}:
                out[field] = [*current, value]
        elif kind == "salary_min":
            currency = search.get("salary_currency") or preference_currency()
            if search.get("salary_min") or (item.get("currency") or currency) != currency:
                continue
            out["salary_min"] = int(value)
        elif kind == "max_experience":
            if search.get("seniority") == "senior" or re.search(r"\b(?:senior|lead|staff|principal)\b", text):
                continue
            out["max_experience_years"] = int(value)
        else:
            continue
        used.append({"id": item["id"], "kind": kind, "value": value})
    if used:
        out["remembered"] = used
    return out


def lifted_by(updates: dict, current: dict) -> dict:
    """More changes a refinement needs: adding a place or a skill the search
    was skipping stops skipping it."""
    asked = {key: updates.get(key) for key in ("locations", "must_have_skills", "nice_to_have_skills")}
    more = {}
    for kind in ("avoid_location", "avoid_skill"):
        field = LIST_KINDS[kind]
        avoided = current.get(field) or []
        kept = [value for value in avoided if not _asked_for(kind, value, asked, "")]
        if field not in updates and len(kept) < len(avoided):
            more[field] = kept
    return more


def company_suggestions(votes: list[dict], known: set[str]) -> list[dict]:
    """Companies the user passed on at least twice without saying why, and
    never liked: worth asking about, never applied by itself. `known` are the
    companies already decided on."""
    latest = {}
    for vote in votes:  # newest first
        latest.setdefault(vote["job_id"], vote)
    liked = {company_key((v.get("job") or {}).get("company")) for v in latest.values() if v["verdict"] > 0}
    passed: dict[str, dict] = {}
    for vote in latest.values():
        name = (vote.get("job") or {}).get("company")
        key = company_key(name)
        if vote["verdict"] < 0 and not vote.get("reason") and key and key not in liked | known:
            passed.setdefault(key, {"kind": "avoid_company", "value": name, "count": 0})["count"] += 1
    return [p for p in passed.values() if p["count"] >= 2]
