"""
Whether a job has the skills the user insists on.

"Must use Python, AWS and FastAPI" is checked against every posting, by code:

  met      the posting names it, or something that can't be used without it
           (FastAPI means Python, Amazon S3 means AWS)
  missing  the whole posting was read and it isn't there
  unknown  it can't be told: Adzuna gives only the first 500 characters, some
           postings name no technology at all, and "Go" may be just a word

A job missing a must-have keeps its score, which says how well it fits the
resume, but it's listed after the others and doesn't count as a good match.
"""

import re

from app.core.skills import ALIASES, find_skills_in_text, is_known, normalize_skill
from app.core.stacks import FRAMEWORKS_OF, technologies_in_title

MET, UNKNOWN, MISSING = "met", "unknown", "missing"

# Ordinary words when lowercase, so `find_skills_in_text` skips them, but a
# technology when written like this
_WRITTEN_LIKE_THIS = re.compile(
    r"(?<![\w.+#])(React(?!\s+(?:to|Native))|Node|REST|S3|EC2|ECS|EKS|ML|GitLab|OpenAI|Ruby|Rust|Rails|Spark|Vite|Snowflake)(?![\w+#])")
# These stay doubtful even then ("Go above and beyond", "Excel in your role")
_DOUBTFUL = re.compile(r"(?<![\w.+#])(Go|C|R|Swift|Dart|Spring|Excel|Oracle|Bootstrap|Lambda|Express|Shell|Jest)(?![\w+#])")

# Skill -> others that can't be used without it
_IMPLIED_BY = {
    **FRAMEWORKS_OF,
    "C#": [".NET"],
    ".NET": ["C#"],
    "Django": ["Django REST Framework"],
    "Spring": ["Spring Boot"],
    "React": ["Next.js"],
    "Node.js": ["Express.js", "NestJS"],
    "SQL": ["PostgreSQL", "MySQL", "SQLite", "SQL Server"],
    "NoSQL": ["MongoDB", "Cassandra", "DynamoDB"],
    "AWS": ["AWS Lambda", "Amazon EC2", "Amazon S3", "Amazon ECS", "Amazon EKS", "CloudFormation", "DynamoDB", "Redshift"],
    "GCP": ["BigQuery"],
    "Kubernetes": ["Helm", "Amazon EKS"],
    "CI/CD": ["Jenkins", "GitHub Actions", "GitLab CI", "Argo CD"],
    "Git": ["GitHub"],
    "Machine Learning": ["Deep Learning", "TensorFlow", "PyTorch", "Keras", "scikit-learn", "XGBoost", "LightGBM"],
    "LLMs": ["LangChain", "LangGraph", "LlamaIndex", "RAG", "Prompt Engineering", "OpenAI API"],
}
_OR = re.compile(r"\s+or\s+", re.IGNORECASE)


def _canonical(skill: str) -> str:
    return normalize_skill(skill) or skill.strip()


def implied_by(skill: str) -> list[str]:
    """Skills that can't be used without this one: FastAPI for Python."""
    return _IMPLIED_BY.get(skill, [])


def read_posting(title: str, text: str, whole: bool) -> dict:
    """The technologies a posting names, kept with the job: its text isn't."""
    both = f"{title or ''}\n{text or ''}"
    named = [*find_skills_in_text(both),
             *(ALIASES[name.lower()] for name in [*_WRITTEN_LIKE_THIS.findall(both), *technologies_in_title(title)])]
    doubtful = {ALIASES[name.lower()] for name in _DOUBTFUL.findall(both)} - set(named)
    return {"named": list(dict.fromkeys(named)), "doubtful": sorted(doubtful), "whole": whole}


def posting_skills(listing: dict, asked_for: list[str] | None = None) -> dict:
    """`read_posting` for a listing, which a job board that read the whole
    posting has done already. Skills outside the taxonomy are looked for by name."""
    read = listing.get("posting_skills") or read_posting(listing.get("title"), listing.get("description"), whole=False)
    text = f"{listing.get('title') or ''}\n{listing.get('description') or ''}".lower()
    others = [part for skill in asked_for or [] for part in _OR.split(_canonical(skill)) if not is_known(part)]
    found = [part for part in others
             if re.search(r"(?<![a-z0-9])" + re.escape(part.lower()) + r"(?![a-z0-9])", text)]
    return {**read, "named": [*read["named"], *(f for f in found if f not in read["named"])]}


def _state_of_one(skill: str, named: set[str], read: dict) -> str:
    if skill.lower() in named or any(other.lower() in named for other in implied_by(skill)):
        return MET
    if skill in (read.get("doubtful") or []):
        return UNKNOWN
    # A posting that names no technology says nothing about this one either,
    # and a skill outside the taxonomy was only looked for in an excerpt
    return MISSING if read.get("whole") and read.get("named") and is_known(skill) else UNKNOWN


def skill_state(skill: str, job: dict) -> str:
    """met, unknown or missing. "Python or Java" needs one of them."""
    read = job.get("posting_skills") or {}
    analyzed = [part for s in [*(job.get("required_skills") or []), *(job.get("preferred_skills") or [])]
                for part in _OR.split(s)]
    named = {_canonical(s).lower() for s in [*(read.get("named") or []), *analyzed]}
    states = {_state_of_one(_canonical(part), named, read) for part in _OR.split(skill) if part.strip()}
    return next((state for state in (MET, UNKNOWN, MISSING) if state in states), UNKNOWN)


def check_skills(job: dict, skills: list[str] | None) -> list[dict]:
    return [{"name": _canonical(skill), "state": skill_state(skill, job)} for skill in skills or []]


def overall(checks: list[dict]) -> str | None:
    """missing if any is, else unknown if any is, else met; None with nothing to check."""
    states = {check["state"] for check in checks}
    return next((state for state in (MISSING, UNKNOWN, MET) if state in states), None)


def lacks_must_have(job: dict) -> bool:
    """For a ranked job: the posting leaves out a skill the user insists on."""
    return job.get("must_have_state") == MISSING
