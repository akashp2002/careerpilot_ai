"""Why a search round fell short, and what the next one does about it."""

import pytest

from app.agents import planner, reflection
from app.agents.diagnosis import diagnose, reasons_missed, suggestions, titles_to_skip

PREFS = {"role": "Backend Engineer", "locations": ["Pune"], "remote_ok": None, "exclude": [], "seniority": "any"}
PROFILE = {"skills": ["Python", "Django"], "experience": [], "projects": []}
PLAN = {"terms": ["Backend Engineer"], "locations": ["Pune"], "sources": ["adzuna", "companies"], "exclude": [],
        "pages": 1, "rationale": ""}


def _job(title="Backend Engineer", tier="weak", seniority=1.0, experience=1.0, stack=1.0, no_details=False, **extra):
    return {"id": title, "title": title, "match_tier": tier, "match_score": 70 if tier == "good" else 40,
            "ranking_signals": {"seniority": seniority, "experience": experience, "stack": stack,
                                "no_details": no_details}, **extra}


def _state(ranked, log=(), **extra):
    return {"ranked_jobs": ranked, "analyzed_jobs": ranked, "plan": PLAN, "preferences": PREFS,
            "candidate_profile": PROFILE, "search_round": 0, "pending_listings": [], "search_log": list(log), **extra}


LEAD = [_job(f"Staff Backend Engineer {i}", seniority=0.1) for i in range(12)]
OTHER = [_job(f"Backend Engineer {i}") for i in range(8)]


def test_experience_counts_only_when_the_posting_states_it():
    unstated = _job(experience=0.5, min_experience_years=None)
    stated = _job(experience=0.5, min_experience_years=6)
    assert reasons_missed([unstated])["too_senior"] == 0
    assert reasons_missed([stated])["too_senior"] == 1


def test_good_matches_are_not_counted_as_misses():
    assert reasons_missed([_job(tier="good", stack=0), _job(stack=0)]) == {
        "missed": 1, "too_senior": 0, "other_language": 1, "little_detail": 0}


def test_only_level_words_seen_on_jobs_that_are_too_much_are_skipped():
    senior_staff = _job("Senior Staff Engineer", seniority=0.1)
    assert titles_to_skip([senior_staff]) == ["staff"]  # it's the "staff" that's too much
    assert titles_to_skip([_job("Senior Engineer", seniority=0.15)]) == ["senior"]
    fits = _job("Lead Backend Engineer", tier="good")
    assert titles_to_skip([_job("Lead Engineer", seniority=0.1), fits]) == []


def test_mostly_senior_jobs_skips_that_level():
    found = diagnose(_state(LEAD + OTHER), set())
    assert (found["problem"], found["skip_titles"]) == ("too_senior", ["staff"])
    assert found["counts"]["too_senior"] == 12


def test_a_level_the_user_asked_for_is_never_skipped():
    asked = PREFS | {"role": "Staff Backend Engineer"}
    assert diagnose(_state(LEAD + OTHER, preferences=asked), set())["problem"] == "unclear"


def test_mostly_another_language_names_theirs():
    java = [_job(f"Backend Engineer {i}", stack=0) for i in range(12)]
    found = diagnose(_state(java + OTHER), set())
    assert (found["problem"], found["add_title"]) == ("other_language", "Python Developer")
    named = PLAN | {"terms": ["Backend Engineer", "Python Developer"]}
    assert diagnose(_state(java + OTHER, plan=named), set())["problem"] == "unclear"  # already searched


def test_a_minor_reason_is_not_the_main_one():
    assert diagnose(_state(LEAD[:4] + OTHER + OTHER), set())["problem"] == "unclear"


def test_a_reason_is_acted_on_once():
    assert diagnose(_state(LEAD + OTHER), {"too_senior"})["problem"] == "unclear"


def test_few_jobs_only_when_none_are_waiting():
    assert diagnose(_state(OTHER), set())["problem"] == "few_jobs"
    assert diagnose(_state(OTHER, pending_listings=[{"id": "x"}]), set())["problem"] == "unclear"


def test_reflection_records_the_reason():
    result = reflection.reflect_node(_state(LEAD + OTHER))
    entry = result["search_log"][0]
    assert result["next_step"] == "broaden"
    assert (entry["decision"], entry["problem"], entry["skip_titles"]) == ("broaden", "too_senior", ["staff"])


ROUND_ONE = [{"step": "search"}, {"step": "reflect", "decision": "broaden", "problem": "unclear", "strong_matches": 1},
             {"step": "plan"}, {"step": "search"}]


def test_stops_when_a_wider_round_added_no_good_match():
    ranked = [_job(tier="good"), *OTHER]
    result = reflection.reflect_node(_state(ranked, ROUND_ONE, search_round=1))
    entry = result["search_log"][0]
    assert result["next_step"] == "review" and entry["decision"] == "stalled" and entry["suggestions"]

    better = reflection.reflect_node(_state([_job(tier="good"), _job(tier="good"), *OTHER], ROUND_ONE, search_round=1))
    assert better["search_log"][0]["decision"] == "broaden"


def test_a_stopped_search_stays_stopped_after_a_rerank():
    log = [*ROUND_ONE, {"step": "reflect", "decision": "stalled", "strong_matches": 1},
           {"step": "feedback", "changed": ["your ratings"]}]
    assert reflection.reflect_node(_state(OTHER, log, search_round=1))["search_log"][0]["decision"] == "stalled"


def test_a_failed_board_is_asked_again_once():
    failed = {"step": "search", "failed_sources": ["adzuna"]}
    first = reflection.reflect_node(_state([], [failed]))["search_log"][0]
    assert (first["decision"], first["problem"]) == ("broaden", "board_failed")

    # It failed again: not a third time for that, but the retry wasn't a wider round either
    second = reflection.reflect_node(_state([], [failed, first, {"step": "plan"}, failed], search_round=1))
    assert (second["search_log"][0]["decision"], second["search_log"][0]["problem"]) == ("broaden", "few_jobs")


async def test_asking_a_board_again_keeps_the_plan_and_calls_no_ai(monkeypatch):
    async def no_ai(*args):
        pytest.fail("no plan needed")

    monkeypatch.setattr(planner, "make_plan", no_ai)
    log = [{"step": "search"}, {"step": "reflect", "problem": "board_failed"}]
    result = await planner.broaden_node(_state([], log))
    assert {k: result["plan"][k] for k in ("terms", "locations", "exclude", "pages")} == {
        k: PLAN[k] for k in ("terms", "locations", "exclude", "pages")}
    assert result["search_round"] == 1 and result["search_log"][0]["mode"] == "retry"


async def test_the_fix_is_applied_whatever_the_model_planned(monkeypatch):
    seen = {}

    async def make_plan(prefs, profile, previous=None, feedback=None):
        seen.update(feedback)
        return {**PLAN, "terms": ["Backend Engineer", "Platform Engineer"], "pages": 2}, [], "agent"

    monkeypatch.setattr(planner, "make_plan", make_plan)
    log = [{"step": "reflect", "problem": "other_language", "counts": {"missed": 9, "other_language": 7},
            "add_title": "Python Developer"},
           {"step": "reflect", "problem": "too_senior", "counts": {"missed": 20, "too_senior": 12},
            "skip_titles": ["staff", "platform"]}]
    waiting = [{"id": "1", "title": "Staff Engineer"}, {"id": "2", "title": "Backend Engineer"}]
    result = await planner.broaden_node(_state([], log, pending_listings=waiting))

    assert "12 of the 20 jobs" in seen["main_reason"]
    assert result["plan"]["terms"] == ["Backend Engineer", "Python Developer", "Platform Engineer"]
    assert result["plan"]["exclude"] == ["staff"]  # never a word of a title being searched
    assert [j["id"] for j in result["pending_listings"]] == ["2"]


def test_suggestions_fit_the_search():
    texts = [s["text"] for s in suggestions(_state(OTHER))]
    assert texts == ["Include remote jobs", "Add another city"]
    hidden = _state(OTHER, preferences=PREFS | {"salary_min": 1500000}, plan=PLAN | {"locations": ["Pune", "Remote"]},
                    analyzed_jobs=[*OTHER, *({**job, "salary_max": 900000} for job in LEAD[:2])])
    assert [s["text"] for s in suggestions(hidden)] == ["Remove the minimum salary (it hides 2 jobs)", "Add another city"]
    only_remote = _state(OTHER, preferences=PREFS | {"locations": ["Remote"], "remote_ok": True}, plan=PLAN | {"locations": ["Remote"]})
    assert [s["text"] for s in suggestions(only_remote)] == ["Try another job title"]
