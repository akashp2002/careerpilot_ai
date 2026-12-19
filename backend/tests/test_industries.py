"""Which industry a posting's company is in."""

import pytest

from app.agents.jd_analysis import jd_analysis_node
from app.core.avoid import offer_for
from app.core.industries import industries_of, split_industries


@pytest.mark.parametrize("text, found", [
    ("We build digital lending for shops", ["fintech"]),
    ("A web3 gaming studio", ["crypto", "gaming"]),
    ("Perks: health insurance, life insurance, bank holidays off", []),
    ("We sell insurance to drivers. Perks: health insurance", ["insurance"]),
    ("", []),
])
def test_industries_come_from_what_the_company_does(text, found):
    assert industries_of({"title": "Backend Engineer", "company": "Acme", "description": text}) == found


def test_words_to_skip_are_sorted_into_industries_and_titles():
    said = "no crypto, sales, startups or banking jobs"
    assert split_industries(["crypto", "sales", "startups", "banking"], said) == (["crypto"], ["sales", "startups", "banking"])


async def test_a_job_keeps_its_industries_once_its_text_is_gone(monkeypatch):
    """From the listing to the card's "why not": the text goes, what it said stays."""
    async def no_ai(**_):
        raise RuntimeError("no AI here")

    monkeypatch.setattr("app.core.job_analyzer.get_structured_completion", no_ai)
    listing = {"id": "1", "source": "adzuna", "title": "Backend Engineer", "company": "Acme", "location": "Pune",
               "description": "Digital payments for small shops. You know Python."}
    state = {"raw_listings": [listing], "preferences": {}, "candidate_profile": {"skills": ["Python"]}}
    job = (await jd_analysis_node(state))["analyzed_jobs"][0]
    assert "description" not in job and job["industries"] == ["fintech"]
    assert offer_for("industry", job, {})["options"][0] == "fintech"
