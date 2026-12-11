from app.agents import job_search


def _patch_sources(monkeypatch, adzuna=None, remoteok=None):
    calls = {"adzuna": [], "remoteok": []}

    async def fake_adzuna(role, location, results_limit=10):
        calls["adzuna"].append((role, location))
        if adzuna:
            return await adzuna(role, location)
        return [{"id": f"{role}-{location}", "source": "adzuna", "title": role, "company": location}]

    async def fake_remoteok(role, results_limit=10):
        calls["remoteok"].append(role)
        if remoteok:
            return await remoteok(role)
        return [{"id": f"r-{role}", "source": "remoteok", "title": role, "company": "Remote Co"}]

    monkeypatch.setattr(job_search, "search_adzuna_via_mcp", fake_adzuna)
    monkeypatch.setattr(job_search, "search_remoteok_via_mcp", fake_remoteok)
    return calls


async def test_searches_adzuna_per_location_and_remoteok_once_per_term(monkeypatch):
    calls = _patch_sources(monkeypatch)
    state = {
        "preferences": {
            "role": "AI Engineer",
            "_expanded_roles": ["AI Engineer", "ML Engineer"],
            "locations": ["mumbai", "bangalore"],
        },
        "raw_listings": [],
    }

    result = await job_search.job_search_node(state)

    assert sorted(calls["adzuna"]) == sorted([
        ("AI Engineer", "mumbai"), ("AI Engineer", "bangalore"),
        ("ML Engineer", "mumbai"), ("ML Engineer", "bangalore"),
    ])
    assert sorted(calls["remoteok"]) == ["AI Engineer", "ML Engineer"]
    assert len(result["raw_listings"]) == 6


async def test_one_failing_source_keeps_the_other_results(monkeypatch):
    async def broken_adzuna(role, location):
        raise RuntimeError("Adzuna is down")

    _patch_sources(monkeypatch, adzuna=broken_adzuna)
    state = {"preferences": {"role": "AI Engineer", "locations": ["pune"]}, "raw_listings": []}

    result = await job_search.job_search_node(state)

    assert [job["source"] for job in result["raw_listings"]] == ["remoteok"]


async def test_cross_posted_jobs_are_deduplicated(monkeypatch):
    async def same_job(role, *_):
        return [{"id": "1", "source": "x", "title": "Data Engineer ", "company": "Acme"}]

    _patch_sources(monkeypatch, adzuna=same_job, remoteok=same_job)
    state = {"preferences": {"role": "Data Engineer", "locations": ["a", "b"]}, "raw_listings": []}

    result = await job_search.job_search_node(state)

    assert len(result["raw_listings"]) == 1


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
