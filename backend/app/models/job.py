from pydantic import BaseModel, Field
from typing import Optional


class AnalyzedJob(BaseModel):
    id: str
    source: str
    title: str
    company: str
    location: str
    redirect_url: str

    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    seniority_level: Optional[str] = None       # e.g. "entry", "mid", "senior"
    min_experience_years: Optional[int] = None
    max_experience_years: Optional[int] = None   # from a range like "3-5 years"
    employment_type: Optional[str] = None        # e.g. "full-time", "contract"
    key_responsibilities: list[str] = Field(default_factory=list)
    description_length: int = 0
    # Every technology the posting names (must_haves.read_posting)
    posting_skills: Optional[dict] = None
    # The industries it names (industries.industries_of)
    industries: Optional[list[str]] = None
    # "llm", or "rules" when the model couldn't analyze it (not cached)
    analysis_method: str = "llm"

    # Floats: Adzuna's predicted salaries have decimals (e.g. 512345.67),
    # and an int field made the whole analysis batch fail validation.
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_currency: Optional[str] = None
    posted_at: Optional[str] = None     # ISO date, when the source gives one
    remote: bool = False