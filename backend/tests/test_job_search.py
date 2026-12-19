from datetime import datetime, timedelta, timezone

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
        "step": "search", "round": 0, "calls": 6, "failed_calls": 0, "failed_sources": [],
        "fetched": 6, "excluded": 0, "off_target": 0, "too_old": 0, "max_age_days": job_search.MAX_POSTING_AGE_DAYS,
        "new": 6, "new_by_source": {"adzuna": 4, "remoteok": 2},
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
    assert result["search_log"][-1]["failed_sources"] == ["adzuna"]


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


def _posting(id, location, source="adzuna", company="Infosys", **extra):
    return {"id": id, "source": source, "title": "AI Engineer", "company": company, "location": location, **extra}


async def test_the_same_job_in_two_cities_is_two_jobs(monkeypatch):
    places = {"Chennai": "Chennai, Tamil Nadu", "Bangalore": "Bangalore, Karnataka"}

    async def by_city(role, location, page):
        return [_posting(f"a-{location}", places[location])]

    async def company_page(role, location, page):  # Infosys' own page has the Bangalore job too
        return [_posting("c-1", "Bengaluru, India", source="company")] if location == "Bangalore" else []

    _patch_sources(monkeypatch, adzuna=by_city, companies=company_page)
    plan = {"terms": ["AI Engineer"], "locations": ["Chennai", "Bangalore"], "sources": ["adzuna", "companies"],
            "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    # one per city, and the company's own posting stands for Bangalore
    assert sorted(j["id"] for j in result["raw_listings"]) == ["a-Chennai", "c-1"]
    assert len(set(result["seen_listing_keys"])) == 2


async def test_a_job_seen_in_one_city_does_not_hide_it_in_another(monkeypatch):
    async def both(role, location, page):
        return [_posting("1", "Bangalore, Karnataka"), _posting("2", "Chennai, Tamil Nadu")]

    _patch_sources(monkeypatch, adzuna=both)
    plan = {"terms": ["AI Engineer"], "locations": ["Chennai"], "sources": ["adzuna"], "exclude": [], "pages": 1}
    seen = [job_board_client.listing_key(_posting("0", "Bengaluru"))]

    result = await job_search.job_search_node(_state(plan, search_round=1, seen_listing_keys=seen))

    assert [j["id"] for j in result["raw_listings"]] == ["2"]


async def test_a_remote_job_abroad_does_not_replace_the_one_open_to_india(monkeypatch):
    async def remote(role):
        return [_posting("us", "Remote, United States", source="remoteok", remote=True),
                _posting("in", "Remote, India", source="remoteok", remote=True)]

    _patch_sources(monkeypatch, remoteok=remote)
    plan = {"terms": ["AI Engineer"], "locations": ["Remote"], "sources": ["remoteok"], "exclude": [], "pages": 1}

    result = await job_search.job_search_node(_state(plan))

    assert [j["id"] for j in result["raw_listings"]] == ["in"]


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



def _posted(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def test_postings_past_the_age_limit_are_dropped_and_counted():
    listings = [
        {"title": "Backend Engineer", "source": "adzuna", "posted_at": _posted(3)},
        {"title": "Backend Engineer", "source": "adzuna", "posted_at": _posted(400)},  # years-old, most likely filled
        {"title": "Backend Engineer", "source": "company", "posted_at": None},  # no date: kept
        {"title": "Backend Engineer", "source": "adzuna", "posted_at": "not a date"},  # unreadable: kept
    ]
    kept, excluded, off_target, too_old = job_search.filter_listings(listings, ["Backend Engineer"], [], max_age_days=60)

    assert [job["posted_at"] for job in kept] == [listings[0]["posted_at"], None, "not a date"]
    assert (excluded, off_target, too_old) == (0, 0, 1)


def test_posting_age_reads_board_dates():
    now = datetime(2026, 3, 1, tzinfo=timezone.utc)
    assert job_search.posting_age_days("2026-02-01T10:00:00Z", now) == 27
    assert job_search.posting_age_days("2026-02-27T00:00:00", now) == 2  # no timezone: taken as UTC
    assert job_search.posting_age_days(None, now) is None


def _job(job_id, title="Backend Engineer", location="Pune, Maharashtra", **extra):
    return {"id": job_id, "title": title, "company": "Acme", "location": location, "description": "",
            "posted_at": _posted(5), **extra}


BEFORE = {"role": "Backend Engineer", "locations": ["Pune", "Bangalore"], "remote_ok": None}


def _kept(jobs, now, exclude=(), order=None):
    return [j["id"] for j in job_search.jobs_that_still_fit(jobs, BEFORE, now, list(exclude), order)]


def test_adding_a_place_keeps_every_job():
    jobs = [_job("pune"), _job("blr", location="Bangalore, Karnataka"), _job("chennai", location="Chennai")]
    assert _kept(jobs, BEFORE | {"locations": ["Pune", "Bangalore", "Hyderabad"]}) == ["pune", "blr", "chennai"]


def test_removing_a_place_drops_only_its_jobs():
    jobs = [_job("pune"), _job("blr", location="Bengaluru, Karnataka"), _job("remote", location="Remote, India", remote=True)]
    assert _kept(jobs, BEFORE | {"locations": ["Bangalore"]}) == ["blr", "remote"]  # Bengaluru is Bangalore


def test_turning_remote_off_drops_remote_jobs():
    jobs = [_job("pune"), _job("remote", location="Remote", remote=True), _job("anywhere", location="Remote, India")]
    assert _kept(jobs, BEFORE | {"remote_ok": False}) == ["pune"]


def test_skipped_words_avoided_industries_and_old_postings_drop_jobs():
    jobs = [
        _job("senior", title="Senior Backend Engineer"),
        _job("fintech", description="A digital lending platform for small shops"),
        _job("old", posted_at=_posted(400)),
        _job("fine"),
    ]
    now = BEFORE | {"avoid_industries": ["fintech"]}
    assert _kept(jobs, now, exclude=["senior"]) == ["fine"]


def test_a_new_role_starts_over():
    assert _kept([_job("pune")], BEFORE | {"role": "Data Analyst"}) == []


def test_kept_jobs_follow_the_last_ranking_up_to_the_cap(monkeypatch):
    monkeypatch.setattr(job_search, "MAX_KEPT_JOBS", 2)
    jobs = [_job("c"), _job("a"), _job("b"), _job("unranked")]
    assert _kept(jobs, BEFORE, order=["a", "b", "c"]) == ["a", "b"]


def _read(job_id, **extra):
    """A job as the graph keeps it once it's read: without its text."""
    return {k: v for k, v in _job(job_id, **extra).items() if k != "description"}


def test_only_remote_drops_the_jobs_in_cities():
    jobs = [_read("pune"), _read("remote", location="Remote", remote=True), _read("nowhere", location="")]
    assert _kept(jobs, BEFORE | {"locations": ["Remote"], "remote_ok": True}) == ["remote"]


def test_an_industry_avoided_later_drops_jobs_already_read():
    jobs = [_read("lender", industries=["fintech"]), _read("shop", industries=["ecommerce"]), _read("plain", industries=[])]
    assert _kept(jobs, BEFORE | {"avoid_industries": ["fintech companies"]}) == ["shop", "plain"]


def test_a_job_whose_industry_is_not_known_is_looked_at_again():
    """Dropped, so that the new search finds it with its text."""
    jobs = [_read("read before industries were noted"), _read("noted", industries=[])]
    assert _kept(jobs, BEFORE | {"avoid_industries": ["fintech"]}) == ["noted"]
    assert _kept(jobs, BEFORE | {"avoid_industries": ["real estate"]}) == []
    assert len(_kept(jobs, BEFORE | {"locations": ["Pune"]})) == 2  # nothing new to check
