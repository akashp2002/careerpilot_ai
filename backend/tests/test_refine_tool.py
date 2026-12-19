"""Plain-language refinement through a typed tool call. The model is faked."""

import json
from types import SimpleNamespace

import pytest

from app.agents.routing import route_after_hitl
from app.core import refine_tool
from app.core.refine_tool import SearchUpdate, apply_update, refine_with_tool
from app.core.search_intent import IntentError

CURRENT = {
    "role": "Backend Engineer", "locations": ["Bangalore"], "remote_ok": None, "salary_min": None,
    "salary_max": None, "salary_currency": "INR", "seniority": "any", "must_have_skills": [],
    "exclude": [], "query": "backend jobs in bangalore",
}
PAID = [{"salary_min": 1_200_000, "salary_max": 1_600_000, "salary_currency": "INR"},
        {"salary_min": None, "salary_max": 2_000_000, "salary_currency": "INR"},
        {"salary_min": 900_000, "salary_max": None, "salary_currency": "INR"},
        {"salary_min": 90_000, "salary_max": 120_000, "salary_currency": "USD"}]


def _apply(message, **update):
    return apply_update(SearchUpdate(**update), CURRENT, message, "INR", PAID)


def test_the_demo_message_becomes_a_typed_change():
    changes, notes = _apply("more remote roles, no fintech, higher pay",
                            remote="prefer", avoid_industries=["fintech"], salary_action="raise")
    assert changes == {"remote_ok": True, "prefer_remote": True, "avoid_industries": ["fintech"],
                       "salary_min": 1_600_000}  # the median of the INR pay shown, rounded up
    assert notes == ["remote roles included and ranked first",
                     "minimum pay set to ₹16 LPA, the middle of the pay these jobs list",
                     "skipping fintech companies"]
    # Where to search changed, so it plans again
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": changes}}) == "planner"


def test_higher_pay_alone_only_reranks():
    changes, notes = apply_update(SearchUpdate(salary_action="raise"), {**CURRENT, "salary_min": 1_500_000},
                                  "higher pay", "INR", PAID)
    assert changes == {"salary_min": 1_800_000}
    assert notes == ["minimum pay raised to ₹18 LPA (from ₹15 LPA)"]
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": changes}}) == "matching_ranking"


def test_higher_pay_without_data_asks():
    with pytest.raises(refine_tool.ClarifyNeeded):
        apply_update(SearchUpdate(salary_action="raise"), CURRENT, "higher pay", "INR", PAID[3:])


def test_amounts_come_from_the_message_not_the_model():
    changes, _ = _apply("at least 18 LPA", salary_action="set_minimum", salary_minimum=180_000)
    assert changes == {"salary_min": 1_800_000}


def test_remote_changes_only_when_the_message_mentions_it():
    changes, _ = _apply("no fintech", remote="only", avoid_industries=["Fintech"])
    assert changes == {"avoid_industries": ["fintech"]}


def test_locations_and_title_words():
    changes, _ = _apply("add Hyderabad, drop Bangalore, no sales roles",
                        add_locations=["Hyderabad"], remove_locations=["bangalore"],
                        exclude_title_words=["sales", "backend"])
    assert changes == {"locations": ["Hyderabad"], "exclude": ["sales"]}  # never the role's own words


def test_a_preferred_skill_only_reranks():
    changes, notes = _apply("prefer AWS", add_nice_to_have_skills=["AWS", "Docker"])  # Docker wasn't said
    assert changes == {"nice_to_have_skills": ["AWS"]}
    assert notes == ["AWS preferred, not required"]
    assert route_after_hitl({"user_feedback": {"approved": False, "updated_preferences": changes}}) == "matching_ranking"


def test_a_must_have_can_become_a_preference_or_be_dropped():
    current = {**CURRENT, "must_have_skills": ["AWS", "golang"]}
    changes, _ = apply_update(SearchUpdate(add_nice_to_have_skills=["AWS"]), current, "AWS is only a preference", "INR", [])
    assert changes == {"must_have_skills": ["golang"], "nice_to_have_skills": ["AWS"]}
    changes, notes = apply_update(SearchUpdate(remove_must_have_skills=["Go"]), current, "Go is no longer a must-have skill",
                                  "INR", [])
    assert changes == {"must_have_skills": ["AWS"]}
    assert notes == ["golang no longer required"]


def test_must_have_skills_need_to_be_named():
    changes, _ = _apply("must use Kafka", add_must_have_skills=["Kafka", "Python"])
    assert changes == {"must_have_skills": ["Kafka"]}


def test_removing_the_last_place_without_remote_asks():
    with pytest.raises(refine_tool.ClarifyNeeded):
        _apply("not Bangalore", remove_locations=["Bangalore"])


def _tool_reply(name, arguments):
    call = SimpleNamespace(function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))
    return SimpleNamespace(tool_calls=[call])


async def test_refine_with_tool_returns_reply_and_changes(monkeypatch):
    calls = []

    async def fake_turn(messages, tools, model, **kwargs):
        calls.append([t["function"]["name"] for t in tools])
        return _tool_reply("update_search", {"remote": "prefer", "salary_action": "keep", "seniority": "keep",
                                             "avoid_industries": ["fintech"]})

    monkeypatch.setattr(refine_tool, "groq_tool_turn", fake_turn)
    intent, changes = await refine_with_tool("more remote roles, no fintech", CURRENT, {}, "INR", PAID)
    assert calls == [["update_search", "ask_question"]]
    assert intent.action == "search"
    assert intent.reply.startswith("Updated: remote roles included and ranked first; skipping fintech companies. ")
    assert "remote first, then in Bangalore" in intent.reply and "skipping fintech companies" in intent.reply
    assert changes == {"remote_ok": True, "prefer_remote": True, "avoid_industries": ["fintech"]}


async def test_a_question_comes_back_as_clarify(monkeypatch):
    async def fake_turn(*args, **kwargs):
        return _tool_reply("ask_question", {"question": "Which city should I add?"})

    monkeypatch.setattr(refine_tool, "groq_tool_turn", fake_turn)
    intent, changes = await refine_with_tool("add a city", CURRENT, {}, "INR", PAID)
    assert (intent.action, intent.reply, changes) == ("clarify", "Which city should I add?", {})


async def test_invalid_tool_arguments_raise_so_the_caller_falls_back(monkeypatch):
    async def fake_turn(*args, **kwargs):
        return _tool_reply("update_search", {"remote": "sometimes", "salary_action": "keep", "seniority": "keep"})

    monkeypatch.setattr(refine_tool, "groq_tool_turn", fake_turn)
    with pytest.raises(IntentError):
        await refine_with_tool("more remote", CURRENT, {}, "INR", PAID)


async def test_a_failed_call_raises_so_the_caller_falls_back(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("quota")

    monkeypatch.setattr(refine_tool, "groq_tool_turn", broken)
    with pytest.raises(IntentError):
        await refine_with_tool("more remote", CURRENT, {}, "INR", PAID)
