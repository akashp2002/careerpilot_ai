"""
Marks what the agent did in a scenario against the facts of the job market.

`wants` in scenarios.json is written by hand and is what the user's words mean;
the agent never sees it. A job is *right* for a scenario when, by its real
facts, it's the kind of job asked for, in a place asked for, at a level and in
a language the candidate has, with at least half the skills it requires, and
breaks nothing the user insisted on.

A scenario is a success when all of these hold:
  - the request was understood: the settings searched with are what was meant
  - no shown job breaks something the user insisted on
  - at least 3 right jobs are in the first 10 (or all of them, if there are fewer)
A scenario with nothing to find succeeds by showing no job as a good match and
offering what could be changed; an unclear one, by asking.
"""

import re

from app.core.avoid import company_key
from app.core.job_locations import location_matches
from app.core.must_haves import implied_by, lacks_must_have
from app.core.skills import normalize_skill
from evals.agent.market import Posting
from evals.agent.play import Played, Step

TOP = 10
ENOUGH_RIGHT_JOBS = 3
GOOD_TIERS = ("strong", "good")
MAX_POSTING_AGE_DAYS = 60
# Years over what the candidate can take before a good match is a wrong one
YEARS_TOO_MANY = 2

LANGUAGES = {
    "Python": ["python", "django", "flask", "fastapi"], "Java": ["java", "spring", "spring boot"],
    "JavaScript": ["javascript", "typescript", "node.js", "express.js", "react", "next.js", "angular", "vue.js", "react native"],
    "Go": ["go"], "Ruby": ["ruby on rails"], "PHP": ["php", "laravel"], "C#": ["c#", ".net"], "C++": ["c++"],
    "Scala": ["scala"],
}
# Close enough that a good match of this kind isn't a mistake
RELATED = {"backend": {"fullstack"}, "frontend": {"fullstack"}, "fullstack": {"backend", "frontend"}, "analyst": {"ba"},
           "ml": {"dataeng"}, "dataeng": {"analyst"}}
# Places a commute away, which the planner may add
NEARBY = [{"Mumbai", "Navi Mumbai", "Thane"}, {"Delhi", "Gurgaon", "Noida"}]
INDUSTRY_WORDS = {"fintech": ["fintech", "digital lending", "digital payments"], "crypto": ["blockchain", "web3", "crypto"]}


def _key(skill: str) -> str:
    return (normalize_skill(skill) or skill).lower()


def _has(skill: str, owned: set[str]) -> bool:
    """One of "Django/FastAPI" is enough, and so is what can't be used without it."""
    return any(_key(part) in owned or {_key(s) for s in implied_by(normalize_skill(part) or part)} & owned
               for part in skill.split("/"))


def _languages(skills: list[str]) -> list[set[str]]:
    found = []
    for skill in skills:
        names = {language for part in skill.split("/") for language, words in LANGUAGES.items() if part.lower() in words}
        if names:
            found.append(names)
    return found


def broken(posting: Posting, wants: dict) -> list[str]:
    """What the user insisted on that this job breaks, as far as its text says."""
    out = []
    places, remote = wants.get("places") or [], wants.get("remote")
    allowed = [*places, *(p for group in NEARBY if group & set(places) for p in group)]
    if posting.remote:
        if remote is False:
            out.append("remote")
        elif "usa" in posting.tags:
            out.append("remote in another country")
    elif not any(location_matches(posting.place, False, place) for place in allowed):
        out.append("place")
    if wants.get("min_pay") and posting.pay and posting.currency == "INR" and posting.pay[1] < wants["min_pay"]:
        out.append("pay")
    if wants.get("internships") is False and posting.internship:
        out.append("internship")
    text = f"{posting.title}\n{posting.company}\n{posting.shown}".lower()
    if any(posting.industry == name and any(word in text for word in INDUSTRY_WORDS[name])
           for name in wants.get("not_industries") or []):
        out.append("industry")
    if company_key(posting.company) in {company_key(c) for c in wants.get("not_companies") or []}:
        out.append("company")
    if posting.days_old > MAX_POSTING_AGE_DAYS:
        out.append("too old")
    return out


def is_right(posting: Posting, wants: dict, candidate: dict) -> bool:
    if posting.kind not in wants["kinds"] or broken(posting, wants):
        return False
    if posting.internship != bool(wants.get("internships")):
        return False
    years = posting.min_years or 0
    if years > candidate["up_to_years"] or (posting.max_years is not None and posting.max_years < candidate["years"] - 1):
        return False
    owned = {_key(s) for s in candidate["profile"]["skills"]}
    languages = _languages(posting.required)
    if languages and not any(names & set(candidate["languages"]) for names in languages):
        return False
    if sum(_has(s, owned) for s in posting.required) * 2 < len(posting.required):
        return False
    named = {_key(part) for s in [*posting.required, *posting.preferred] for part in s.split("/")}
    if any(not _has(s, named) for s in wants.get("must_skills") or []):
        return False
    return not any(_has(s, {_key(r) for r in posting.required if "/" not in r}) for s in wants.get("without_skills") or [])


def is_mistake(posting: Posting, job: dict, wants: dict, candidate: dict) -> str | None:
    """Why a job shown as a good match isn't one; None when it's defensible."""
    if job["match_tier"] not in GOOD_TIERS or lacks_must_have(job):
        return None
    if posting.kind not in {*wants["kinds"], *(k for kind in wants["kinds"] for k in RELATED.get(kind, ()))}:
        return "another kind of job"
    if posting.says_years and (posting.min_years or 0) > candidate["up_to_years"] + YEARS_TOO_MANY:
        return "too senior"
    languages = _languages([s for s in posting.required if re.search(re.escape(s.split("/")[0]), posting.shown)])
    if languages and not any(names & set(candidate["languages"]) for names in languages):
        return "another language"
    return None


def understood(preferences: dict, wants: dict, said: str = "") -> list[str]:
    """The settings that aren't what the user meant. A skill they named themself
    ("Python jobs") may be taken as a must."""
    wrong = []
    places = {p for p in preferences.get("locations") or [] if p.lower() != "remote"}
    skipped = preferences.get("avoid_locations") or []
    places = {p for p in places if not any(location_matches(p, False, s) for s in skipped)}
    asked = wants.get("places") or []
    if len(places) != len(asked) or not all(any(location_matches(p, False, a) for a in asked) for p in places):
        wrong.append("places")
    if wants.get("remote") is not None and bool(preferences.get("remote_ok")) != wants["remote"]:
        wrong.append("remote")
    if (preferences.get("salary_min") or None) != wants.get("min_pay"):
        wrong.append("pay")
    insisted, meant = preferences.get("must_have_skills") or [], {_key(s) for s in wants.get("must_skills") or []}
    if not meant <= {_key(s) for s in insisted} or any(
            _key(s) not in meant and s.lower() not in said.lower() for s in insisted):
        wrong.append("must-have skills")
    return wrong


def mark(played: Played, postings: dict[str, Posting], candidates: dict) -> dict:
    """Everything measured in one scenario, with the reasons it failed."""
    scenario, candidate = played.scenario, candidates[played.scenario["who"]]
    out = {"id": scenario["id"], "group": scenario["group"], "why": [], "tokens": played.tokens,
           "seconds": round(played.seconds, 1), "lookups": played.lookups}
    moves = scenario.get("then") or []
    if played.error or len(played.steps) != 1 + len(moves):
        return {**out, "success": False, "why": [played.error or "it stopped early"]}

    # What only a board that was down had can't be found
    down = set(scenario.get("down") or [])
    postings = {id_: posting for id_, posting in postings.items() if posting.board not in down}

    # Every step is checked, with what the user has asked for up to then
    wants: dict = dict(scenario.get("wants") or {})
    said = scenario["say"]
    out |= {"shown": 0, "breaks": 0, "good": 0, "mistakes": 0, "choices": 0, "right_choices": 0}
    for number, (step, move) in enumerate(zip(played.steps, [scenario, *moves])):
        if number:
            wants = {**wants, **(move.get("wants") or {})}
            said += "\n" + move.get("say", "")
        expect = move.get("expect")
        if "pass_on" not in move:  # search or change the search, or ask: the right choice
            out["choices"] += 1
            out["right_choices"] += step.asked == (expect == "asks")
        if step.asked != (expect == "asks"):
            out["why"].append(f"asked: {step.reply[:80]}" if step.asked else "should have asked")
            break
        if step.asked:
            continue
        _mark_step(out, step, wants, said, expect, candidate, postings, f"after \"{move.get('say') or move.get('reason')}\": " if number else "")
        if step.passed_on:
            before = _right_in_top(played.steps[number - 1], wants, candidate, postings)
            out["feedback"] = {"right_before": before, "right_after": _right_in_top(step, wants, candidate, postings),
                               "still_shown_high": step.passed_on in [j["id"] for j in step.ranked[:TOP]]}
            if out["feedback"]["still_shown_high"] and len(step.ranked) > TOP:
                out["why"].append("the job passed on is still in the first 10")
    _mark_effort(out, played)
    return {**out, "success": not out["why"]}


def _right_in_top(step: Step, wants: dict, candidate: dict, postings: dict) -> int:
    return sum(is_right(postings[j["id"]], wants, candidate) for j in step.ranked[:TOP])


def _mark_step(out: dict, step: Step, wants: dict, said: str, expect: str | None, candidate: dict, postings: dict, when: str) -> None:
    wrong = understood(step.preferences, wants, said)
    if wrong:
        out["why"].append(f"{when}misunderstood: {', '.join(wrong)}")

    shown = [(postings[job["id"]], job) for job in step.ranked]
    breaks = [(p, reasons) for p, _ in shown if (reasons := broken(p, wants))]
    out["shown"] += len(shown)
    out["breaks"] += len(breaks)
    if breaks:
        posting, reasons = breaks[0]
        out["why"].append(f"{when}{len(breaks)} shown job(s) break a must, e.g. {posting.title} at {posting.company}: {reasons[0]}")
    good = [(p, j) for p, j in shown if j["match_tier"] in GOOD_TIERS and not lacks_must_have(j)]
    mistakes = [(p, why) for p, j in good if (why := is_mistake(p, j, wants, candidate))]
    out["good"] += len(good)
    out["mistakes"] += len(mistakes)
    out.setdefault("mistake_list", []).extend(f"{p.title} at {p.company}: {why}" for p, why in mistakes)

    reflect = next((e for e in reversed(step.log) if e.get("step") == "reflect"), {})
    if expect == "nothing":
        if good:
            out["why"].append(f"{when}showed {len(good)} good match(es) where there are none")
        if not reflect.get("suggestions"):
            out["why"].append(f"{when}didn't say what could be changed")
        return

    # A job on two boards counts once
    right = {}
    for posting in postings.values():
        if is_right(posting, wants, candidate):
            right.setdefault(posting.number, []).append(posting.id)
    read = sum(any(i in step.read for i in ids) for ids in right.values())
    top = {job["id"] for job in step.ranked[:TOP]}
    in_top = sum(any(i in top for i in ids) for ids in right.values())
    out.setdefault("right", []).append(len(right))
    out.setdefault("read_right", []).append(read / len(right) if right else 1)
    out.setdefault("top_right", []).append(in_top / min(TOP, len(right)) if right else 1)
    if in_top < min(ENOUGH_RIGHT_JOBS, len(right)):
        out["why"].append(f"{when}only {in_top} of {len(right)} right jobs in the first {TOP}")

    if len(step.rounds) > 1:
        first, last = ({j["id"] for j in r[:TOP]} for r in (step.rounds[0], step.rounds[-1]))
        count = lambda top_: sum(any(i in top_ for i in ids) for ids in right.values())  # noqa: E731
        out.setdefault("searched_again", []).append({"before": count(first), "after": count(last), "rounds": len(step.rounds) - 1})


def _mark_effort(out: dict, played: Played) -> None:
    known: set[str] = set()
    wasted = 0
    for call in played.adzuna_calls:
        wasted += not set(call["returned"]) - known
        known |= set(call["returned"])
    plans = [e for step in played.steps for e in step.log if e.get("step") == "plan"]
    out |= {"adzuna_calls": len(played.adzuna_calls), "wasted_calls": wasted,
            "plans_by": sorted({e["mode"] for e in plans})}


def summarize(marks: list[dict]) -> dict:
    """The scores of a whole run."""
    total = lambda name, of=marks: sum(m.get(name) or 0 for m in of)  # noqa: E731
    mean = lambda values: round(sum(values) / len(values), 3) if values else None  # noqa: E731
    share = lambda part, whole: round(part / whole, 3) if whole else None  # noqa: E731
    wins = [m for m in marks if m["success"]]
    failures = [m for m in marks if m["group"] == "failure"]
    again = [a for m in marks for a in m.get("searched_again") or []]
    feedback = [m["feedback"] for m in marks if m.get("feedback")]
    return {
        "task_success": share(len(wins), len(marks)),
        "constraints_kept": share(total("shown") - total("breaks"), total("shown")),
        "good_matches_defensible": share(total("good") - total("mistakes"), total("good")),
        "right_jobs_read": mean([v for m in marks for v in m.get("read_right") or []]),
        "right_jobs_in_first_10": mean([v for m in marks for v in m.get("top_right") or []]),
        "recovered_from_failures": share(sum(m["success"] for m in failures), len(failures)),
        "search_or_ask_right": share(total("right_choices"), total("choices")),
        "searched_again": len(again),
        "searched_again_found_more": sum(a["after"] > a["before"] for a in again),
        "searched_again_found_fewer": sum(a["after"] < a["before"] for a in again),
        "feedback_kept_right_jobs": share(sum(f["right_after"] >= f["right_before"] for f in feedback), len(feedback)),
        "adzuna_calls_wasted": share(total("wasted_calls"), total("adzuna_calls")),
        "tokens_per_success": round(total("tokens") / len(wins)) if wins else None,
        "ai_seconds_per_search": mean([m["seconds"] for m in marks]),
    }
