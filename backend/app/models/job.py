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
    employment_type: Optional[str] = None        # e.g. "full-time", "contract"
    key_responsibilities: list[str] = Field(default_factory=list)
    description_length: int = 0

    # Floats: Adzuna's predicted salaries have decimals (e.g. 512345.67),
    # and an int field made the whole analysis batch fail validation.
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_currency: Optional[str] = None