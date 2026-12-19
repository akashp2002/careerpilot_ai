"""
Which industry a job's company is in, as far as the posting says.

"No fintech" is about the company, and an industry rarely appears in a job
title, so it is looked for in the title, the company name and the description,
with the words postings use for it. An industry not listed here is matched as
written.

A posting's text isn't kept once it has been read, so what it said about the
industry is noted on the job (`industries_of`) for changes made later.
"""

import re

INDUSTRY_TERMS = {
    "fintech": ["fintech", "financial technology", "neobank", "digital lending", "lending platform",
                "payment gateway", "payments platform", "digital payments"],
    "crypto": ["crypto", "cryptocurrency", "blockchain", "web3", "defi", "nft"],
    "gambling": ["gambling", "betting", "casino", "real money gaming", "fantasy sports"],
    "edtech": ["edtech", "ed-tech", "education technology", "online learning platform"],
    "adtech": ["adtech", "ad tech", "advertising technology", "programmatic advertising"],
    "healthtech": ["healthtech", "health tech", "healthcare technology", "digital health"],
    "insurance": ["insurance", "insurtech"],
    "banking": ["banking", "bank"],
    "consulting": ["consulting", "consultancy"],
    "staffing": ["staffing", "recruitment agency", "placement agency"],
    "defense": ["defense", "defence", "military"],
    "ecommerce": ["e-commerce", "ecommerce", "online retail"],
    "gaming": ["gaming", "game studio", "video games"],
}
TEXT_CHARS = 3000
_KNOWN = {*INDUSTRY_TERMS, *(term for terms in INDUSTRY_TERMS.values() for term in terms)}
_COMPANIES = re.compile(r"\s+(?:company|companies|firms?|startups?|industry|sector)$")
# Perks any employer offers: "health insurance" doesn't make it an insurer
_PERKS = re.compile(r"\b(?:health|medical|life|group|accident\w*|dental|term)\s+insurance\b"
                    r"|\binsurance\s+(?:cover\w*|benefits?|plans?|polic\w+)\b|\bbank\s+holidays?\b")


def word_pattern(words: list[str]) -> re.Pattern | None:
    """Matches any of the words, as whole words, in lower-case text."""
    words = [w.strip().lower() for w in words if w and w.strip()]
    if not words:
        return None
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w) for w in words) + r")(?![a-z0-9])")


def industry_name(words: str) -> str:
    """"Fintech companies" is "fintech"."""
    return _COMPANIES.sub("", " ".join(words.lower().split()))


def industry_pattern(industries: list[str]) -> re.Pattern | None:
    names = [industry_name(industry or "") for industry in industries or []]
    return word_pattern([term for name in names for term in INDUSTRY_TERMS.get(name) or [name]])


_PATTERNS = {name: industry_pattern([name]) for name in INDUSTRY_TERMS}


def company_text(job: dict) -> str:
    """What a posting says about its company, without the perks."""
    text = f"{job.get('title') or ''}\n{job.get('company') or ''}\n{(job.get('description') or '')[:TEXT_CHARS]}"
    return _PERKS.sub(" ", text.lower())


def industries_of(job: dict) -> list[str]:
    """The industries listed above that the posting names. Noted on the job
    when it was read, or read now while the text is at hand."""
    if job.get("industries") is not None:
        return job["industries"]
    text = company_text(job)
    return [name for name, pattern in _PATTERNS.items() if pattern.search(text)]


def split_industries(words: list[str], user_text: str) -> tuple[list[str], list[str]]:
    """(industries, other words) among what a user wants to skip. "No
    consulting" is about companies, "no consulting roles" about the job title."""
    industries, others = [], []
    text = " ".join(user_text.lower().split())
    for word in words:
        name = industry_name(word)
        of_the_job = re.search(r"(?<![a-z0-9])" + re.escape(name) + r"\s+(?:jobs?|roles?|positions?|work)\b", text)
        if name in _KNOWN and not of_the_job:
            industries += [name] if name not in industries else []
        else:
            others.append(word)
    return industries, others
