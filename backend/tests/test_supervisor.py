import json

from app.agents import supervisor


def _fake_cache(monkeypatch):
    store = {}

    async def get(key):
        return store.get(key)

    async def save(key, terms):
        store[key] = terms

    monkeypatch.setattr(supervisor, "_get_cached_terms", get)
    monkeypatch.setattr(supervisor, "_save_terms_to_cache", save)
    return store


def _llm_returns(monkeypatch, *results):
    results = list(results)
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(supervisor, "get_structured_completion", fake)
    return calls


def _state(role, skills):
    return {"preferences": {"role": role}, "candidate_profile": {"skills": skills}}


def test_cache_key_depends_on_skills_not_their_order_or_case():
    a = supervisor._cache_key("AI Engineer", ["Python", "LangGraph"])
    assert a == supervisor._cache_key(" ai engineer ", ["langgraph", "python"])
    assert a != supervisor._cache_key("AI Engineer", ["Java", "Spring"])


async def test_users_with_different_skills_get_their_own_expansion(monkeypatch):
    store = _fake_cache(monkeypatch)
    calls = _llm_returns(
        monkeypatch,
        json.dumps({"titles": ["Machine Learning Engineer"]}),
        json.dumps({"titles": ["Backend AI Engineer"]}),
    )

    first = await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))
    second = await supervisor.supervisor_node(_state("AI Engineer", ["Java"]))

    assert first["preferences"]["_expanded_roles"] == ["AI Engineer", "Machine Learning Engineer"]
    assert second["preferences"]["_expanded_roles"] == ["AI Engineer", "Backend AI Engineer"]
    assert len(calls) == 2 and len(store) == 2
    assert calls[0]["json_schema"] is supervisor.TITLES_SCHEMA


async def test_same_role_and_skills_reuse_the_cache(monkeypatch):
    _fake_cache(monkeypatch)
    calls = _llm_returns(monkeypatch, json.dumps({"titles": ["ML Engineer"]}))

    await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))
    again = await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))

    assert len(calls) == 1
    assert again["preferences"]["_expanded_roles"] == ["AI Engineer", "ML Engineer"]


async def test_failed_expansion_is_not_cached(monkeypatch):
    store = _fake_cache(monkeypatch)
    _llm_returns(monkeypatch, RuntimeError("Groq down"), json.dumps({"titles": ["ML Engineer"]}))

    first = await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))
    assert first["preferences"]["_expanded_roles"] == ["AI Engineer"]
    assert store == {}

    second = await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))
    assert second["preferences"]["_expanded_roles"] == ["AI Engineer", "ML Engineer"]


async def test_alternates_are_deduplicated_and_capped(monkeypatch):
    _fake_cache(monkeypatch)
    titles = ["ai engineer", "ML Engineer", "ml engineer ", "Applied AI Engineer", "AI Scientist", "Extra"]
    _llm_returns(monkeypatch, json.dumps({"titles": titles}))

    result = await supervisor.supervisor_node(_state("AI Engineer", ["PyTorch"]))

    assert result["preferences"]["_expanded_roles"] == [
        "AI Engineer", "ML Engineer", "Applied AI Engineer", "AI Scientist",
    ]
