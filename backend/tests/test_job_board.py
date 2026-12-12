import asyncio

from app.mcp_servers import job_board_client, job_board_server


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.is_error = status_code >= 400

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
    assert [[job["id"] for job in r] for r in results] == [["remoteok-1"], ["remoteok-3"], ["remoteok-2"]]
    assert results[0][0]["source"] == "remoteok"
    assert results[0][0]["location"] == "Remote"
    assert results[0][0]["salary_currency"] == "USD"


async def test_adzuna_tool_maps_listings_through_mcp(monkeypatch):
    monkeypatch.setattr(job_board_server, "COUNTRY", "in")
    http = _use_fake_http(monkeypatch, {
        "results": [{
            "id": 42,
            "title": "Backend Engineer",
            "company": {"display_name": "Acme"},
            "location": {"display_name": "Pune"},
            "description": "Build APIs &amp; services",
            "salary_min": 512345.67,
            "redirect_url": "https://adzuna/42",
        }],
    })

    jobs = await job_board_client.search_adzuna_via_mcp("Backend Engineer", "Pune", results_limit=5)

    assert jobs == [{
        "id": "adzuna-42", "source": "adzuna", "title": "Backend Engineer", "company": "Acme",
        "location": "Pune", "description": "Build APIs & services", "salary_min": 512345.67,
        "salary_max": None, "salary_currency": "INR", "redirect_url": "https://adzuna/42",
        "posted_at": None, "remote": False,
    }]
    assert http.calls[0][1]["where"] == "Pune"
    assert http.calls[0][1]["results_per_page"] == 5
    assert http.calls[0][1]["max_days_old"] == job_board_server.MAX_POSTING_AGE_DAYS  # only recent postings


def test_clean_description_strips_html_and_entities():
    raw = "<p>We&#39;re hiring!</p><ul><li>Python &amp; Django</li><li>5+ yrs</li></ul><br/>Apply&nbsp;now"
    assert job_board_server.clean_description(raw) == "We're hiring!\nPython & Django\n5+ yrs\nApply now"


def test_clean_description_handles_missing_and_long_text():
    assert job_board_server.clean_description(None) == ""
    assert len(job_board_server.clean_description("x" * 10_000)) == job_board_server.MAX_DESCRIPTION_CHARS


import pytest  # noqa: E402


@pytest.mark.parametrize("role, title, tags, expected", [
    ("Python Developer", "Sales Development Representative", [], False),
    ("Python Developer", "Senior Python Engineer", [], True),
    ("Python Developer", "Senior Backend Engineer", ["python", "django"], True),
    ("Python Developer", "Senior Backend Engineer", ["go"], False),
    ("Backend Engineer", "Enterprise Sales Engineer", [], False),
    ("Backend Engineer", "Back-End Developer (Node.js)", [], True),
    ("Machine Learning Engineer", "Senior ML Engineer", [], True),
    ("Data Scientist", "Data Engineer", [], False),
    ("Product Designer", "Senior Product Designer", [], True),
    ("Full Stack Developer", "Full-Stack Engineer", [], True),
    ("Senior Python Developer", "Python Developer", [], True),
])
def test_role_matches_title(role, title, tags, expected):
    assert job_board_server.role_matches_title(role, title, tags) is expected


SECRET_KEY = "adzuna-secret-1234567890"


async def test_adzuna_errors_never_include_the_key(monkeypatch):
    import httpx

    monkeypatch.setattr(job_board_server, "APP_KEY", SECRET_KEY)

    class FailingHttp:
        def __init__(self, outcome):
            self.outcome = outcome

        async def get(self, url, params=None):
            full_url = str(httpx.URL(url, params=params))
            assert SECRET_KEY in full_url  # the key really is in the URL
            if self.outcome == "timeout":
                raise httpx.ConnectTimeout(f"timed out connecting to {full_url}")
            return FakeResponse({}, status_code=self.outcome)

    for outcome in ("timeout", 401, 500):
        monkeypatch.setattr(job_board_server, "_http", lambda o=outcome: FailingHttp(o))
        with pytest.raises(RuntimeError) as excinfo:
            await job_board_client.search_adzuna_via_mcp("Python Developer", "Bangalore")
        assert SECRET_KEY not in str(excinfo.value)
        assert "app_key" not in str(excinfo.value)


def test_log_output_masks_credentials(monkeypatch):
    import logging

    from app.core.logging_config import REDACTED, RedactingFormatter, configure_logging

    monkeypatch.setenv("ADZUNA_APP_KEY", SECRET_KEY)
    formatter = RedactingFormatter("%(message)s")
    url = f"https://api.adzuna.com/v1/api/jobs/in/search/1?app_id=abc&app_key={SECRET_KEY}&where=Pune"

    record = logging.LogRecord("x", logging.WARNING, __file__, 1, "GET %s failed", (url,), None)
    line = formatter.format(record)
    assert SECRET_KEY not in line
    assert f"app_key={REDACTED}&where=Pune" in line

    try:
        raise ValueError(f"boom {SECRET_KEY}")
    except ValueError:
        import sys
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    assert SECRET_KEY not in formatter.format(record)  # tracebacks too

    configure_logging()
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


@pytest.mark.parametrize("role, title, expected", [
    ("Backend Engineer", "Backend Support Engineer", False),
    ("Software Engineer", "Technical Support Engineer", False),
    ("Data Engineer", "Pre-Sales Data Engineer", False),
    ("Software Engineer", "Customer Success Engineer", False),
    ("Software Engineer", "Software Engineer, Customer Data", True),
    ("Solutions Engineer", "Senior Solutions Engineer", True),
    ("Support Engineer", "Technical Support Engineer", True),
])
def test_titles_for_a_different_job_function_do_not_match(role, title, expected):
    assert job_board_server.role_matches_title(role, title) is expected
