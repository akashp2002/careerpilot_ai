"""
Facts read from a job posting by rules rather than by a model.

The model only sees an excerpt and can infer numbers that aren't there
(three years of experience "because it's an SDE 2 role"). These rules read
the whole posting and only report what it states, so where they find
something it takes priority over the model.
"""

import re

from app.core.skills import aliases_for, find_skills_in_text, is_known, normalize_skill

# ── Experience ────────────────────────────────────────────────────────────────

_NUM = r"(\d{1,2}(?:\.\d)?)"
_YEARS = r"(?:years?|yrs?)"
_RANGE_RE = re.compile(rf"{_NUM}\s*\+?\s*(?:-|–|—|to)\s*{_NUM}\s*\+?\s*{_YEARS}(?![\w-])", re.IGNORECASE)
_SINGLE_RE = re.compile(
    rf"(?:(?:minimum|min\.?|at least|over|more than)\s+(?:of\s+)?)?{_NUM}\s*(\+|plus)?\s*{_YEARS}(?![\w-])",
    re.IGNORECASE,
)
_EXPERIENCE_WORD = re.compile(r"experience|exp\b|expertise|background|working (?:in|with|on)", re.IGNORECASE)
_NOT_EXPERIENCE = re.compile(r"^\s*(?:old|ago|of age|warranty|in business|of (?:history|operations|existence))", re.IGNORECASE)
_FRESHER = re.compile(r"\bfreshers?\b|\bno (?:prior )?experience (?:required|needed)\b|\b0\s*(?:-|–|to)\s*1\s*years?\b",
                      re.IGNORECASE)
MAX_PLAUSIBLE_YEARS = 25


def _number(text: str) -> int:
    return int(float(text))


def _experience_matches(text: str):
    """(min, max, start) for each years-of-experience mention, in text order."""
    taken = []
    for match in _RANGE_RE.finditer(text):
        taken.append((match.start(), match.end(), _number(match.group(1)), _number(match.group(2))))
    for match in _SINGLE_RE.finditer(text):
        if any(start <= match.start() < end for start, end, *_ in taken):
            continue  # part of a range
        # "5 years" and "5+ years" both set a minimum, not a maximum
        taken.append((match.start(), match.end(), _number(match.group(1)), None))
    for start, end, low, high in sorted(taken):
        if _NOT_EXPERIENCE.match(text[end:end + 25]):
            continue
        if low > MAX_PLAUSIBLE_YEARS or (high is not None and high > MAX_PLAUSIBLE_YEARS):
            continue
        if high is not None and high < low:
            low, high = high, low
        context = text[max(0, start - 60):end + 80]
        yield low, high, bool(_EXPERIENCE_WORD.search(context)), start


def experience_requirement(text: str) -> tuple[int, int | None] | None:
    """(min_years, max_years or None) the posting asks for, or None if it doesn't say.

    The first mention that talks about experience wins (the main
    requirement usually comes before ones about a particular tool);
    failing that, the first "N+ years" at all.
    """
    text = text or ""
    matches = list(_experience_matches(text))
    for low, high, about_experience, _ in matches:
        if about_experience:
            return low, high
    if matches:
        low, high, _, _ = matches[0]
        return low, high
    if _FRESHER.search(text):
        return 0, 1
    return None


def first_experience_line(text: str) -> str | None:
    """The line holding the experience requirement, for building excerpts."""
    text = text or ""
    for _, _, about_experience, start in _experience_matches(text):
        if about_experience:
            line_start = text.rfind("\n", 0, start) + 1
            line_end = text.find("\n", start)
            return text[line_start:line_end if line_end != -1 else len(text)].strip()[:300]
    return None


# ── Seniority and employment type ─────────────────────────────────────────────

SENIORITY_LEVELS = ["entry", "mid", "senior", "lead"]

# Checked in order: "Associate Director" is a lead role, "Senior Intern" an internship
_TITLE_LEVELS = [
    (re.compile(r"\b(?:intern|internship|trainee|apprentice)\b", re.IGNORECASE), "entry"),
    # "Manager" alone is a job family (product, account, assistant manager),
    # not a people-lead level; these kinds of manager are
    (re.compile(r"\b(?:staff|principal|lead|head|director|architect|vp)\b|"
                r"\b(?:engineering|senior|general|group|delivery|development|team|program)\s+(?:product\s+)?manager\b",
                re.IGNORECASE), "lead"),
    (re.compile(r"\b(?:senior|sr)\b", re.IGNORECASE), "senior"),
    (re.compile(r"\b(?:junior|jr|graduate|fresher|entry[- ]level|associate)\b", re.IGNORECASE), "entry"),
]


def seniority_from_title(title: str) -> str | None:
    for pattern, level in _TITLE_LEVELS:
        if pattern.search(title or ""):
            return level
    return None


def seniority_from_years(min_years: int | None) -> str | None:
    if min_years is None:
        return None
    if min_years <= 1:
        return "entry"
    if min_years <= 4:
        return "mid"
    return "senior"


EMPLOYMENT_TYPES = ["full-time", "part-time", "contract", "internship"]
_EMPLOYMENT_ALIASES = {
    "full time": "full-time", "fulltime": "full-time", "permanent": "full-time", "full-time employee": "full-time",
    "part time": "part-time", "contractor": "contract", "contractual": "contract", "freelance": "contract",
    "temporary": "contract", "fixed-term": "contract", "intern": "internship", "internships": "internship",
}


def normalize_employment_type(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    value = _EMPLOYMENT_ALIASES.get(value, value)
    return value if value in EMPLOYMENT_TYPES else None


def employment_type_from_text(title: str, text: str) -> str | None:
    title = (title or "").lower()
    if re.search(r"\b(?:intern|internship|trainee|apprentice)\b", title):
        return "internship"
    if re.search(r"\b(?:contract|contractual|freelance|consultant)\b", title):
        return "contract"
    if re.search(r"\bpart[- ]time\b", title):
        return "part-time"
    body = (text or "").lower()
    if re.search(r"\b(?:contract (?:role|position|basis|to hire)|contractual|fixed[- ]term)\b", body):
        return "contract"
    if re.search(r"\b(?:full[- ]time|permanent (?:role|position))\b", body):
        return "full-time"
    return None


# ── Skills ────────────────────────────────────────────────────────────────────

# Not things a resume lists or a matcher can check; they only ever showed
# up as "missing" on every job
SOFT_SKILLS = {
    "communication", "communication skills", "written communication", "verbal communication",
    "teamwork", "team player", "collaboration", "problem solving", "problem-solving", "leadership",
    "stakeholder management", "time management", "attention to detail", "critical thinking",
    "analytical skills", "analytical thinking", "interpersonal skills", "ownership", "adaptability",
    "english", "english proficiency", "presentation skills", "self-motivated", "multitasking",
    "creativity", "work ethic", "curiosity", "accountability", "fast learner", "learning agility",
    "organizational skills", "decision making", "negotiation", "customer focus", "team leadership",
}
# Phrases about people, attitudes or vague abilities rather than something
# a candidate can list ("Finance stakeholders", "execution mindset")
_NOT_A_SKILL = re.compile(
    r"\b(?:stakeholders?|owners?|smes?|partners?|teams?|leaders?|mindset|attitude|culture|passion|capabilit(?:y|ies)|"
    r"excellence|ability|abilities|degree|bachelor'?s?|master'?s?|ph\.?d\.?|graduate)\b",
    re.IGNORECASE,
)
MAX_SKILL_WORDS = 5
MAX_REQUIRED_SKILLS = 12
MAX_PREFERRED_SKILLS = 8
_ALTERNATIVE_SPLIT = re.compile(r"\s+or\s+|\s+/\s+", re.IGNORECASE)
_STOP_WORDS = {"and", "of", "the", "with", "for", "in", "on", "to", "a", "an", "using", "based", "strong",
               "experience", "knowledge", "skills", "understanding", "proficiency", "familiarity", "hands"}


def _token_re(alias: str) -> re.Pattern:
    # + # . count as part of a token: "C" isn't found inside "C++"
    return re.compile(r"(?<![a-z0-9+#.])" + re.escape(alias) + r"(?![a-z0-9+#]|\.[a-z0-9])")


def _stem(word: str) -> str:
    return word[:5] if len(word) > 5 else word


def is_grounded(skill: str, text: str) -> bool:
    """Whether the posting actually mentions the skill.

    Known skills are looked for under any of their names ("k8s" for
    Kubernetes); other phrases need most of their words in the text
    ("pipeline building" is grounded by "build pipelines").
    """
    text = (text or "").lower()
    canonical = normalize_skill(skill) or skill
    names = {skill.lower(), canonical.lower(), *aliases_for(canonical)}
    if any(_token_re(name).search(text) for name in names if name):
        return True
    words = [w for w in re.findall(r"[a-z0-9+#.]+", skill.lower()) if w not in _STOP_WORDS]
    if not words or is_known(canonical):
        return False
    found = sum(1 for w in words if _stem(w) in text)
    return found / len(words) >= 0.6


def clean_skills(skills, text: str, limit: int) -> list[str]:
    """Canonical, grounded, deduplicated skills, most important first.

    "X or Y" stays one entry (the job takes either), keeping only the
    alternatives the posting mentions.
    """
    cleaned, seen = [], set()
    for raw in skills or []:
        if not isinstance(raw, str):
            continue
        parts = []
        for part in _ALTERNATIVE_SPLIT.split(raw):
            name = normalize_skill(part)
            if (not name or name.lower() in SOFT_SKILLS or len(name.split()) > MAX_SKILL_WORDS
                    or _NOT_A_SKILL.search(name)):
                continue
            if is_grounded(name, text) and name.lower() not in {p.lower() for p in parts}:
                parts.append(name)
        key = " or ".join(sorted(p.lower() for p in parts))
        if not parts or key in seen:
            continue
        seen.add(key)
        cleaned.append(" or ".join(parts))
        if len(cleaned) == limit:
            break
    return cleaned


def skills_from_text(title: str, text: str, limit: int = 8) -> list[str]:
    """Known technologies named in the title or text, for postings the model found nothing in."""
    return find_skills_in_text(f"{title or ''}\n{text or ''}")[:limit]
