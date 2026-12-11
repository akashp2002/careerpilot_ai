from datetime import datetime
from types import SimpleNamespace

import pytest

from app.ingestion import company_boards
from app.ingestion.company_boards import jobs_from_response, parse_ashby, parse_greenhouse, parse_lever, to_rows
from app.mcp_servers import job_board_server

BOARD = {"ats": "greenhouse", "slug": "acme", "name": "Acme"}


def test_greenhouse_posting_is_parsed_and_unescaped():
    job = parse_greenhouse({
        "id": 42, "title": "Backend Engineer", "location": {"name": "Bengaluru, India"},
        "content": "&lt;p&gt;Build &amp;amp; ship APIs&lt;/p&gt;",
        "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/42",
        "first_published": "2026-12-01T04:32:27-05:00",
    }, BOARD)
    assert job["job_id"] == 42 and job["location"] == "Bengaluru, India"
    assert "<p>" not in job["description"] and "Build" in job["description"]
    assert job["posted_at"] == datetime(2026, 12, 1, 9, 32, 27)


def test_lever_posting_includes_lists_and_yearly_salary():
    job = parse_lever({
        "id": "abc", "text": "Data Engineer",
        "categories": {"location": "Pune", "allLocations": ["Pune", "Remote - India"]},
        "workplaceType": "hybrid", "country": "IN",
        "descriptionPlain": "About us", "lists": [{"text": "What you'll do", "content": "<li>Pipelines</li>"}],
        "hostedUrl": "https://jobs.lever.co/acme/abc", "createdAt": 1757916149833,
        "salaryRange": {"min": 100000, "max": 150000, "currency": "INR", "interval": "per-month-salary"},
    }, BOARD)
    assert job["location"] == "Pune, Remote - India"
    assert "Pipelines" in job["description"] and "What you'll do" in job["description"]
    assert job["salary"] == (1_200_000, 1_800_000, "INR")


def test_ashby_salary_and_remote():
    job = parse_ashby({
        "id": "x1", "title": "ML Engineer", "location": "Remote", "isRemote": True,
        "secondaryLocations": [{"location": "Bengaluru"}], "descriptionPlain": "Train models",
        "jobUrl": "https://jobs.ashbyhq.com/acme/x1", "publishedAt": "2026-11-01T00:00:00.000+00:00",
        "compensation": {"compensationTiers": [{"components": [
            {"compensationType": "Equity", "minValue": 1},
            {"compensationType": "Salary", "interval": "1 YEAR", "minValue": 2000000, "maxValue": 3000000, "currencyCode": "INR"},
        ]}]},
    }, BOARD)
    assert job["is_remote"] and job["location"] == "Remote, Bengaluru"
    assert job["salary"] == (2_000_000, 3_000_000, "INR")


def test_hourly_pay_is_not_turned_into_a_salary():
    job = parse_lever({"id": "h", "text": "Tutor", "hostedUrl": "u",
                       "salaryRange": {"min": 20, "max": 30, "currency": "USD", "interval": "per-hour-wage"}}, BOARD)
    assert job["salary"] == (None, None, "USD")


def test_rows_keep_only_jobs_open_to_india_and_drop_duplicates():
    raw = [
        {"id": 1, "title": "Backend Engineer", "location": {"name": "Bengaluru, India"}, "absolute_url": "u1"},
        {"id": 1, "title": "Backend Engineer", "location": {"name": "Bengaluru, India"}, "absolute_url": "u1"},
        {"id": 2, "title": "Backend Engineer", "location": {"name": "Remote, United Kingdom"}, "absolute_url": "u2"},
        {"id": 3, "title": "Backend Engineer", "location": {"name": "Remote"}, "absolute_url": "u3"},
        {"id": 4, "title": "", "location": {"name": "Pune"}, "absolute_url": "u4"},
    ]
    rows = to_rows("greenhouse", BOARD, raw)
    assert [r["id"] for r in rows] == ["greenhouse-acme-1", "greenhouse-acme-3"]
    assert rows[0]["company"] == "Acme" and rows[0]["title_norm"] == " backend engineer "
    assert rows[1]["is_remote"] is True


def test_unlisted_ashby_jobs_are_ignored():
    data = {"jobs": [{"id": "a", "isListed": True}, {"id": "b", "isListed": False}, {"id": "c"}]}
    assert [j["id"] for j in jobs_from_response("ashby", data)] == ["a", "c"]
    assert jobs_from_response("lever", {"ok": False}) == []


def test_board_list_is_valid():
    boards = company_boards.load_boards()
    assert len(boards) >= 50
    assert all(b["ats"] in company_boards.API_URLS and b["slug"] and b["name"] for b in boards)
    assert len({(b["ats"], b["slug"]) for b in boards}) == len(boards)


class _FakeSession:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def scalars(self, query):
        self.queries.append(str(query.compile(compile_kwargs={"literal_binds": True})))
        return SimpleNamespace(all=lambda: self.rows)


def _row(id, title, location, remote=False):
    return SimpleNamespace(id=id, title=title, company="Acme", location=location, is_remote=remote,
                           description="d", salary_min=None, salary_max=None, salary_currency=None, url=f"https://x/{id}",
                           posted_at=None)


async def test_company_search_checks_title_and_location(monkeypatch):
    session = _FakeSession([
        _row("1", "Senior Backend Engineer", "Bengaluru, India"),
        _row("2", "Backend Engineer", "Pune"),
        _row("3", "Backend Engineer", "Remote", remote=True),
        _row("4", "Backend Support Engineer", "Bengaluru"),
    ])
    monkeypatch.setattr(job_board_server, "AsyncSessionLocal", lambda: session)

    found = await job_board_server.search_company_jobs("Backend Engineer", "Bangalore")
    assert [j["id"] for j in found] == ["1"]
    assert found[0]["source"] == "company" and found[0]["redirect_url"] == "https://x/1"
    assert "' backend '" in session.queries[0]

    remote = await job_board_server.search_company_jobs("Backend Engineer", "Remote")
    assert [j["id"] for j in remote] == ["3"]


async def test_company_search_pages(monkeypatch):
    rows = [_row(str(i), "Data Engineer", "Pune") for i in range(15)]
    monkeypatch.setattr(job_board_server, "AsyncSessionLocal", lambda: _FakeSession(rows))
    first = await job_board_server.search_company_jobs("Data Engineer", "Pune", results_limit=10, page=1)
    second = await job_board_server.search_company_jobs("Data Engineer", "Pune", results_limit=10, page=2)
    assert len(first) == 10 and len(second) == 5


async def test_a_server_error_is_retried_once(monkeypatch):
    import httpx
    monkeypatch.setattr(company_boards, "RETRY_DELAY_SECONDS", 0)
    replies = iter([httpx.Response(502), httpx.Response(200, json={"jobs": [{"id": 1}]})])
    transport = httpx.MockTransport(lambda request: next(replies))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await company_boards.fetch_board(client, BOARD) == [{"id": 1}]

    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await company_boards.fetch_board(client, BOARD)


def test_analysis_excerpt_skips_the_company_story():
    from app.core.job_analyzer import analysis_excerpt
    text = "About us\n" + "We are a great company. " * 200 + "\nWhat you'll do\nBuild APIs in Go.\nRequirements\n3+ years of Python."
    excerpt = analysis_excerpt(text, 500)
    assert excerpt == "What you'll do\nBuild APIs in Go.\nRequirements\n3+ years of Python."
    text = "About us\n" + "We are great. " * 100 + "\nResponsibilities\n" + "Build things. " * 100
    assert analysis_excerpt(text, 500).startswith("Responsibilities")
    assert analysis_excerpt("short", 500) == "short"
    no_headings = "x" * 900
    assert analysis_excerpt(no_headings, 500) == "x" * 500
