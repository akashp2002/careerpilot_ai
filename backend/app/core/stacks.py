"""
The main technology a job is built on, and whether the candidate works with it.

A job's skill list mixes the thing that decides ("Java") with things anyone
might have ("REST APIs", "microservices"), so counting matches rates a Ruby on
Rails job as a fine one for a Python developer. Languages and their frameworks
are grouped here into stacks: knowing Django means knowing Python, and a job
asking for Spring Boot is a Java job.
"""

import re
from collections import Counter

from app.core.skills import find_skills_in_text, normalize_skill

_STACKS = {
    "Python": ["Python", "Django", "Django REST Framework", "Flask", "FastAPI"],
    "Java": ["Java", "Spring", "Spring Boot"],
    "JavaScript": ["JavaScript", "TypeScript", "Node.js", "Express.js", "NestJS", "React", "React Native", "Next.js",
                   "Vue.js", "Angular", "Svelte", "Redux", "jQuery"],
    "Go": ["Go"],
    ".NET": ["C#", ".NET"],
    "Ruby": ["Ruby", "Ruby on Rails"],
    "PHP": ["PHP", "Laravel"],
    "C/C++": ["C", "C++"],
    "Rust": ["Rust"],
    "Scala": ["Scala"],
    "Kotlin": ["Kotlin"],
    "Swift": ["Swift", "Objective-C"],
    "Dart": ["Dart", "Flutter"],
    "Elixir": ["Elixir"],
    "Haskell": ["Haskell"],
}
# Language -> what is written in it ("FastAPI" for Python). Objective-C isn't Swift.
FRAMEWORKS_OF = {stack: [s for s in skills if s != stack] for stack, skills in _STACKS.items()
                 if stack in skills and stack not in ("Swift", ".NET") and len(skills) > 1}
_STACK_OF = {skill: stack for stack, skills in _STACKS.items() for skill in skills}
_SEPARATORS = re.compile(r"\s+or\s+|/", re.IGNORECASE)

# Ordinary English words elsewhere, so `find_skills_in_text` skips them, but a
# capitalised one in a job title is the technology. Not "Go To Market".
_TITLE_ONLY = re.compile(
    r"(?<![\w.])(?:(React|Ruby|Rust|Swift|Dart|Node|Rails)(?![\w+#])|(Go)(?=\s*(?:/|,|\)|$|Backend|Developer|Engineer|Software|Programmer)))")

# Title words that say nothing about the kind of work
_GENERIC_TITLE_WORDS = {
    "senior", "sr", "junior", "jr", "lead", "staff", "principal", "associate", "mid", "level", "i", "ii", "iii", "1",
    "2", "3", "software", "application", "applications", "web", "development", "developer", "engineer", "engineering",
    "programmer", "sde", "swe", "api", "and", "with",
}
_DEVELOPER_WORDS = {"developer", "engineer", "programmer", "sde", "swe"}
_FRONTEND_ROLE = re.compile(r"\b(front[\s-]?end|full[\s-]?stack)\b", re.IGNORECASE)
_DEVELOPER_ROLE = re.compile(r"\b(software|back[\s-]?end|front[\s-]?end|full[\s-]?stack|developer|programmer|sde|swe)\b",
                             re.IGNORECASE)


def _each_stack(skills) -> list[str]:
    """The stack of every listed skill that belongs to one, repeats included."""
    found = []
    for skill in skills or []:
        names = [skill, *_SEPARATORS.split(skill)]
        found += {_STACK_OF[c] for c in (normalize_skill(n) or n for n in names) if c in _STACK_OF}
    return found


def _stacks_in_text(text: str) -> set[str]:
    return set(_each_stack(find_skills_in_text(text or "")))


def technologies_in_title(title: str) -> list[str]:
    """The ones that are ordinary words elsewhere: "Go" in "Go Developer"."""
    return [a or b for a, b in _TITLE_ONLY.findall(title or "")]


def stacks_in_title(title: str) -> set[str]:
    return _stacks_in_text(title) | set(_each_stack(technologies_in_title(title)))


class CandidateStacks:
    def __init__(self, skills: list[str], resume_text: str, role: str = "", must_have: list[str] | None = None):
        listed = Counter(_each_stack(skills))
        self.known = set(listed) | _stacks_in_text(resume_text)
        # What they work with most (all of them in a tie), and any stack this
        # search asks for: someone moving to Java wants Java jobs, whatever
        # their resume says
        self.main = {stack for stack, count in listed.items() if count == max(listed.values())}
        self.main |= stacks_in_title(role) | set(_each_stack(must_have))
        if "JavaScript" in self.known and _FRONTEND_ROLE.search(role or ""):
            self.main.add("JavaScript")
        self.wants_developer_jobs = bool(_DEVELOPER_ROLE.search(role or ""))


def stack_fit(job: dict, candidate: CandidateStacks) -> float | None:
    """1 when the job uses the candidate's main stack, 0.5 another one they
    know, 0 none of theirs; None when either side names no stack.

    A stack in the title decides; otherwise any of the required ones will do,
    as postings often list several languages when one is enough."""
    wanted = stacks_in_title(job.get("title")) or set(_each_stack(job.get("required_skills")))
    if not wanted or not (candidate.main or candidate.known):
        return None
    if wanted & candidate.main:
        return 1.0
    return 0.5 if wanted & candidate.known else 0.0


def title_is_their_stack(title: str, candidate: CandidateStacks) -> bool:
    """ "Python Developer" is the job a Python backend engineer is looking for.

    Only for someone looking for developer jobs, and only when the title adds
    nothing else: "Python Data Engineer" is different work."""
    if not candidate.wants_developer_jobs or not stacks_in_title(title) & candidate.main:
        return False
    text = (title or "").lower()
    for skill in [*_STACK_OF, "golang", "rails", "node"]:
        text = re.sub(r"(?<![a-z0-9])" + re.escape(skill.lower()) + r"(?![a-z0-9+#])", " ", text)
    words = set(re.findall(r"[a-z0-9]+", text))
    return bool(words & _DEVELOPER_WORDS) and words <= _GENERIC_TITLE_WORDS
