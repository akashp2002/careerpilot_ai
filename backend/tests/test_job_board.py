import asyncio

from app.mcp_servers import job_board_client, job_board_server


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class FakeHttp:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def get(self, url, params=None):
        self.calls.append((url, params))
        await asyncio.sleep(0.01)  # let concurrent callers pile up
        return FakeResponse(self.payload)


REMOTEOK_FEED = [
    {"legal": "API terms"},
    {"id": 1, "position": "Senior Python Developer", "company": "A", "url": "https://a"},
    {"id": 2, "position": "Graphic Designer", "company": "B", "url": "https://b"},
    {"id": 3, "position": "Machine Learning Engineer", "company": "C", "url": "https://c"},
]


def _use_fake_http(monkeypatch, payload):
    http = FakeHttp(payload)
    monkeypatch.setattr(job_board_server, "_http", lambda: http)
    monkeypatch.setattr(job_board_server, "_remoteok_feed", None)
    monkeypatch.setattr(job_board_server, "_remoteok_lock", asyncio.Lock())
    return http


async def test_remoteok_feed_downloaded_once_for_concurrent_terms(monkeypatch):
    http = _use_fake_http(monkeypatch, REMOTEOK_FEED)

    results = await asyncio.gather(
        job_board_client.search_remoteok_via_mcp("Python Developer"),
        job_board_client.search_remoteok_via_mcp("Machine Learning Engineer"),
        job_board_client.search_remoteok_via_mcp("Graphic Designer"),
    )

    assert len(http.calls) == 1
    assert [[job["id"] for job in r] for r in results] == [["1"], ["3"], ["2"]]
    assert results[0][0]["source"] == "remoteok"
    assert results[0][0]["location"] == "Remote"


async def test_adzuna_tool_maps_listings_through_mcp(monkeypatch):
    http = _use_fake_http(monkeypatch, {
        "results": [{
            "id": 42,
            "title": "Backend Engineer",
            "company": {"display_name": "Acme"},
            "location": {"display_name": "Pune"},
            "description": "Build APIs",
            "redirect_url": "https://adzuna/42",
        }],
    })

    jobs = await job_board_client.search_adzuna_via_mcp("Backend Engineer", "Pune", results_limit=5)

    assert jobs == [{
        "id": "42", "source": "adzuna", "title": "Backend Engineer", "company": "Acme",
        "location": "Pune", "description": "Build APIs", "salary_min": None,
        "salary_max": None, "redirect_url": "https://adzuna/42",
    }]
    assert http.calls[0][1]["where"] == "Pune"
    assert http.calls[0][1]["results_per_page"] == 5
