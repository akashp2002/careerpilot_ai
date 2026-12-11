from pydantic import BaseModel, Field
from typing import Literal, Optional


class Basics(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    summary: Optional[str] = None


class Experience(BaseModel):
    company: Optional[str] = None
    title: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    bullets: list[str] = Field(default_factory=list)


class Education(BaseModel):
    institution: str
    degree: Optional[str] = None
    field: Optional[str] = None
    graduation_date: Optional[str] = None

class Project(BaseModel):
    name: str
    description: Optional[str] = None
    technologies: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    link: Optional[str] = None


class ParsedResume(BaseModel):
    basics: Basics
    skills: list[str] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    raw_text: str

VerificationStatus = Literal["verified", "partial", "unverified"]


class VerificationFlag(BaseModel):
    field_path: str         # e.g. "experience[0].company"
    label: str = ""         # human-readable, e.g. "Experience 1 · company"
    value: str              # the extracted value being checked
    status: VerificationStatus = "verified"
    match_score: float      # 0-100 match confidence against the resume text
    flagged: bool           # True when the value couldn't be found in the resume
    evidence: Optional[str] = None  # the resume text the value was found in


class VerifiedResume(BaseModel):
    parsed: ParsedResume
    flags: list[VerificationFlag] = Field(default_factory=list)
    flagged_count: int = 0          # values not found in the resume text
    partial_count: int = 0          # values only partly found
    skill_sources: dict[str, list[str]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    source_format: str = "pdf"
    reused: bool = False            # same file as last time: nothing re-parsed

class JobSearchRequest(BaseModel):
    role: str
    locations: list[str]
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    remote_ok: Optional[bool] = None