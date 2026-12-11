import pytest

from app.agents import job_search
from app.mcp_servers import job_board_client


@pytest.fixture(autouse=True)
def _empty_cache():
    job_board_client.clear_cache()
    yield
    job_board_client.clear_cache()


def _patch_sources(monkeypatch, adzuna=None, remoteok=None, companies=None):
    calls = {"adzuna": [], "remoteok": [], "companies": []}

    async def fake_companies(role, location, results_limit=10, page=1):
        calls["companies"].append((role, location, page))
        return await companies(role, location, page) if companies else []

    async def fake_adzuna(role, location, results_limit=10, page=1):
        calls["adzuna"].append((role, location, page))
        if adzuna:
            return await adzuna(role, location, page)
        return [{"id": f"{role}-{location}-{page}", "source": "adzuna", "title": role, "company": f"{location}{page}"}]

    async def fake_remoteok(role, results_limit=10):
        calls["remoteok"].append((role, results_limit))
        if remoteok:
            return await remoteok(role)
        return [{"id": f"r-{role}", "source": "remoteok", "title": role, "company": "Remote Co"}]

    monkeypatch.setattr(job_search, "search_adzuna_via_mcp", fake_adzuna)
    monkeypatch.setattr(job_search, "search_remoteok_via_mcp", fake_remoteok)
    monkeypatch.setattr(job_search, "search_company_jobs_via_mcp", fake_companies)
    return calls


def _state(plan, **extra):
    return {"preferences": {"role": plan["terms"][0]}, "plan": plan, "raw_listings": [], **extra}


async def test_runs_every_term_and_city_and_remoteok_once_per_term(monkeypatch):
    calls = _patch_sources(monkeypatch)
    plan = {"terms": ["AI Engineer", "ML Engineer"], "locations": ["Mumbai", "Bangalore", "Remote"],
            "sources": ["adzuna", "remoteok"], "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert sorted(calls["adzuna"]) == sorted([
        ("AI Engineer", "Mumbai", 1), ("AI Engineer", "Bangalore", 1),
        ("ML Engineer", "Mumbai", 1), ("ML Engineer", "Bangalore", 1),
    ])  # "Remote" isn't sent to Adzuna
    assert [term for term, _ in calls["remoteok"]] == ["AI Engineer", "ML Engineer"]
    assert len(result["raw_listings"]) == 6
    assert result["search_log"][-1] | {} == {
        "step": "search", "round": 0, "calls": 6, "failed_calls": 0,
        "fetched": 6, "excluded": 0, "off_target": 0, "new": 6, "new_by_source": {"adzuna": 4, "remoteok": 2},
    }


async def test_remoteok_is_skipped_when_the_plan_leaves_it_out(monkeypatch):
    calls = _patch_sources(monkeypatch)
    plan = {"terms": ["Data Analyst"], "locations": ["Pune"], "sources": ["adzuna"], "exclude": [], "pages": 1}

    await job_search.job_search_node(_state(plan))

    assert calls["remoteok"] == []


async def test_excluded_and_off_target_titles_are_dropped(monkeypatch):
    async def mixed(role, location, page):
        return [
            {"id": "1", "source": "adzuna", "title": "Software Engineer II", "company": "A"},
            {"id": "2", "source": "adzuna", "title": "Technical Support Engineer", "company": "B"},
            {"id": "3", "source": "adzuna", "title": "Software Sales Engineer", "company": "C"},
            {"id": "4", "source": "adzuna", "title": "Salesforce Software Developer", "company": "D"},
        ]

    _patch_sources(monkeypatch, adzuna=mixed)
    plan = {"terms": ["Software Engineer"], "locations": ["Pune"], "sources": ["adzuna"],
            "exclude": ["sales"], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert [j["title"] for j in result["raw_listings"]] == ["Software Engineer II", "Salesforce Software Developer"]
    log = result["search_log"][-1]
    assert (log["excluded"], log["off_target"]) == (1, 1)  # "sales" is a word, so Salesforce stays


async def test_remoteok_results_are_not_refiltered_by_title(monkeypatch):
    async def tagged(role):  # matched server-side on its python tag
        return [{"id": "r1", "source": "remoteok", "title": "Backend Engineer", "company": "R"}]

    _patch_sources(monkeypatch, remoteok=tagged)
    plan = {"terms": ["Python Developer"], "locations": ["Remote"], "sources": ["remoteok"], "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert [j["id"] for j in result["raw_listings"]] == ["r1"]


async def test_broadened_round_passes_on_only_new_listings(monkeypatch):
    _patch_sources(monkeypatch)
    plan = {"terms": ["Data Engineer"], "locations": ["Pune"], "sources": ["adzuna"], "exclude": [], "pages": 2}
    seen = [job_board_client.listing_key({"title": "Data Engineer", "company": "Pune1"})]

    result = await job_search.job_search_node(_state(plan, search_round=1, seen_listing_keys=seen))

    assert [j["company"] for j in result["raw_listings"]] == ["Pune2"]
    # Only the new key: the state's reducer merges it with the ones seen before
    assert result["seen_listing_keys"] == [job_board_client.listing_key({"title": "Data Engineer", "company": "Pune2"})]
    assert result["search_log"][-1]["round"] == 1


async def test_fresh_adzuna_calls_are_capped_but_cached_ones_are_free(monkeypatch):
    calls = _patch_sources(monkeypatch)
    monkeypatch.setattr(job_search, "MAX_NEW_ADZUNA_CALLS", 3)
    cached = job_board_client.adzuna_arguments("T0", "C0", 10, 1)
    monkeypatch.setattr(job_search, "is_cached", lambda tool, args: args == cached)
    plan = {"terms": ["T0", "T1"], "locations": ["C0", "C1", "C2"], "sources": ["adzuna"], "exclude": [], "pages": 1}

    await job_search.job_search_node(_state(plan))

    assert len(calls["adzuna"]) == 4  # the cached call plus 3 fresh ones
    assert ("T0", "C0", 1) in calls["adzuna"]


async def test_one_failing_source_keeps_the_other_results(monkeypatch):
    async def broken_adzuna(role, location, page):
        raise RuntimeError("Adzuna is down")

    _patch_sources(monkeypatch, adzuna=broken_adzuna)
    plan = {"terms": ["AI Engineer"], "locations": ["Pune"], "sources": ["adzuna", "remoteok"], "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert [job["source"] for job in result["raw_listings"]] == ["remoteok"]
    assert result["search_log"][-1]["failed_calls"] == 1


async def test_old_checkpoints_without_a_plan_still_search(monkeypatch):
    calls = _patch_sources(monkeypatch)
    state = {"preferences": {"role": "AI Engineer", "_expanded_roles": ["AI Engineer", "ML Engineer"],
                             "locations": ["Pune"]}, "raw_listings": []}

    await job_search.job_search_node(state)

    assert sorted(calls["adzuna"]) == [("AI Engineer", "Pune", 1), ("ML Engineer", "Pune", 1)]


async def test_cross_posted_jobs_are_deduplicated(monkeypatch):
    async def same_job(role, *_):
        return [{"id": "1", "source": "x", "title": "Data Engineer ", "company": "Acme"}]

    _patch_sources(monkeypatch, adzuna=same_job, remoteok=same_job)
    plan = {"terms": ["Data Engineer"], "locations": ["A", "B"], "sources": ["adzuna", "remoteok"], "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert len(result["raw_listings"]) == 1


async def test_client_reuses_a_recent_result(monkeypatch):
    sent = []

    class FakeClient:
        def __init__(self, server):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def call_tool(self, name, arguments, raise_on_error=False):
            sent.append((name, arguments))
            return type("R", (), {"is_error": False, "data": [{"id": "a", "title": "X"}]})()

    monkeypatch.setattr(job_board_client, "Client", FakeClient)

    first = await job_board_client.search_adzuna_via_mcp("Data Engineer", "Pune")
    first[0]["title"] = "changed by the caller"
    second = await job_board_client.search_adzuna_via_mcp("data engineer", "pune")

    assert len(sent) == 1
    assert second == [{"id": "a", "title": "X"}]  # callers get copies
    assert job_board_client.is_cached("search_jobs", job_board_client.adzuna_arguments("Data Engineer", "Pune"))


def test_listings_interleave_sources_so_truncation_keeps_both():
    from app.mcp_servers.job_board_client import _dedupe_listings

    adzuna = [{"id": f"adzuna-{i}", "source": "adzuna", "title": f"A{i}", "company": "x"} for i in range(30)]
    remoteok = [{"id": f"remoteok-{i}", "source": "remoteok", "title": f"R{i}", "company": "y"} for i in range(3)]

    ordered = _dedupe_listings(adzuna + remoteok)
    first_25_sources = [job["source"] for job in ordered[:25]]

    assert first_25_sources.count("remoteok") == 3
    assert len(ordered) == 33
    # deterministic regardless of the order the APIs returned results in
    assert _dedupe_listings(list(reversed(adzuna + remoteok))) == ordered


async def test_company_index_is_searched_for_every_term_place_and_page_without_budget(monkeypatch):
    calls = _patch_sources(monkeypatch)
    plan = {"terms": ["T0", "T1"], "locations": ["Pune", "Remote"], "sources": ["companies"], "exclude": [], "pages": 2}
    await job_search.job_search_node(_state(plan))
    assert len(calls["companies"]) == 2 * 2 * 2
    assert calls["adzuna"] == [] and calls["remoteok"] == []


async def test_company_postings_win_over_the_same_job_from_an_aggregator(monkeypatch):
    async def adzuna(role, location, page):
        return [{"id": "a1", "source": "adzuna", "title": "Data Engineer", "company": "Acme", "description": "short"}]

    async def companies(role, location, page):
        return [{"id": "c1", "source": "company", "title": "Data Engineer", "company": "Acme", "description": "full"}]

    _patch_sources(monkeypatch, adzuna=adzuna, companies=companies)
    plan = {"terms": ["Data Engineer"], "locations": ["Pune"], "sources": ["adzuna", "companies"], "exclude": [], "pages": 1}
    result = await job_search.job_search_node(_state(plan))
    assert [job["source"] for job in result["raw_listings"]] == ["company"]
    assert result["search_log"][-1]["new_by_source"] == {"company": 1}


async def test_remoteok_jobs_tied_to_another_country_are_off_target(monkeypatch):
    async def remoteok(role):
        return [
            {"id": "r1", "source": "remoteok", "title": "Data Engineer", "company": "A", "location": "Remote, USA only"},
            {"id": "r2", "source": "remoteok", "title": "Data Engineer", "company": "B", "location": "Worldwide"},
            {"id": "r3", "source": "remoteok", "title": "Data Engineer", "company": "C", "location": ""},
        ]

    _patch_sources(monkeypatch, remoteok=remoteok)
    plan = {"terms": ["Data Engineer"], "locations": ["Remote"], "sources": ["remoteok"], "exclude": [], "pages": 1}
    result = await job_search.job_search_node(_state(plan))
    assert sorted(job["id"] for job in result["raw_listings"]) == ["r2", "r3"]
    assert result["search_log"][-1]["off_target"] == 1

