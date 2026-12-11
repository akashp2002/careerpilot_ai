"""Checks every value the LLM extracted against the resume text itself.

Each value gets a status:

* verified   - found in the resume; the surrounding text is kept as evidence
* partial    - only partly found (reworded, a typo corrected, words apart)
* unverified - not found: the model may have misread or invented it

The previous version fuzzy-matched each value anywhere in the text, so short
values ("Go", "C", "AWS") always "matched" some substring and projects were
never checked. Matching here is on whole tokens, skills are checked under
all their aliases, and dates are compared as month + year.
"""
import re
import unicodedata

from rapidfuzz import fuzz

from app.core.skills import aliases_for
from app.models.resume import ParsedResume, VerificationFlag, VerifiedResume

VERIFIED_SCORE = 90      # fuzzy score at or above which reworded text counts as found
PARTIAL_SCORE = 75
LONG_VALUE_CHARS = 20    # values this long are compared fuzzily, shorter ones by tokens
EVIDENCE_PADDING = 40

_FOLD = {**{c: "-" for c in "–—−‐‑"}, "‘": "'", "’": "'", "“": '"', "”": '"'}
_BULLETS = set("•·▪●◦■□►▶➢✓✔")
_TOKEN_RE = re.compile(r"[a-z0-9+#]+")
_PRESENT = {"present", "current", "currently", "now", "ongoing", "till date", "to date", "today"}
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _fold_char(ch: str):
    for c in unicodedata.normalize("NFKC", ch).lower():
        yield _FOLD.get(c, c)


def normalize(text: str) -> str:
    out, prev_space = [], True
    for ch in text or "":
        for c in _fold_char(ch):
            if c.isspace() or c in _BULLETS:
                if prev_space:
                    continue
                c, prev_space = " ", True
            else:
                prev_space = False
            out.append(c)
    return "".join(out).strip()


class ResumeText:
    """The resume normalized for matching, with a map back to the original
    characters so evidence can be quoted as written."""

    def __init__(self, raw: str):
        self.raw = raw or ""
        chars, index, prev_space = [], [], True
        for i, ch in enumerate(self.raw):
            for c in _fold_char(ch):
                if c.isspace() or c in _BULLETS:
                    if prev_space:
                        continue
                    c, prev_space = " ", True
                else:
                    prev_space = False
                chars.append(c)
                index.append(i)
        self.norm = "".join(chars)
        self.index = index
        self.tokens = set(_TOKEN_RE.findall(self.norm))
        self.digits = re.sub(r"\D", "", self.raw)

    def find(self, value_norm: str) -> tuple[int, int] | None:
        """Span of the value as whole tokens ("C" doesn't match "C++" or "CSS")."""
        if not value_norm:
            return None
        pattern = r"(?<![a-z0-9+#])" + re.escape(value_norm) + r"(?![a-z0-9+#])"
        match = re.search(pattern, self.norm)
        return match.span() if match else None

    def evidence(self, start: int, end: int) -> str:
        if not self.index or start >= len(self.index):
            return ""
        orig_start = self.index[start]
        orig_end = self.index[min(end, len(self.index)) - 1] + 1
        lo = max(0, orig_start - EVIDENCE_PADDING)
        hi = min(len(self.raw), orig_end + EVIDENCE_PADDING)
        # widen to word boundaries so the quote doesn't start mid-word
        while lo > 0 and not self.raw[lo - 1].isspace():
            lo -= 1
        while hi < len(self.raw) and not self.raw[hi].isspace():
            hi += 1
        snippet = re.sub(r"\s+", " ", self.raw[lo:hi]).strip()
        return ("…" if lo > 0 else "") + snippet + ("…" if hi < len(self.raw) else "")


def _flag(path: str, label: str, value: str, status: str, score: float, evidence: str | None = None) -> VerificationFlag:
    return VerificationFlag(
        field_path=path, label=label, value=value, status=status,
        match_score=round(score, 1), flagged=status == "unverified", evidence=evidence or None,
    )


def check_text(text: ResumeText, path: str, label: str, value: str) -> VerificationFlag:
    value_norm = normalize(value)
    span = text.find(value_norm)
    if span:
        return _flag(path, label, value, "verified", 100, text.evidence(*span))

    if len(value_norm) >= LONG_VALUE_CHARS:
        alignment = fuzz.partial_ratio_alignment(value_norm, text.norm)
        if alignment is None:
            return _flag(path, label, value, "unverified", 0)
        score = alignment.score
        evidence = text.evidence(alignment.dest_start, alignment.dest_end) if score >= PARTIAL_SCORE else None
        status = "verified" if score >= VERIFIED_SCORE else "partial" if score >= PARTIAL_SCORE else "unverified"
        return _flag(path, label, value, status, score, evidence)

    tokens = _TOKEN_RE.findall(value_norm)
    if not tokens:
        return _flag(path, label, value, "verified", 100)
    coverage = sum(t in text.tokens for t in tokens) / len(tokens)
    if len(tokens) > 1 and coverage >= 0.5:
        return _flag(path, label, value, "partial", coverage * 100)
    if len(value_norm) >= 5:
        alignment = fuzz.partial_ratio_alignment(value_norm, text.norm)
        if alignment and alignment.score >= VERIFIED_SCORE:  # e.g. a typo the model fixed
            return _flag(path, label, value, "partial", alignment.score,
                         text.evidence(alignment.dest_start, alignment.dest_end))
    return _flag(path, label, value, "unverified", coverage * 100)


def check_skill(text: ResumeText, path: str, value: str, label: str = "Skill") -> VerificationFlag:
    for alias in aliases_for(value):
        span = text.find(normalize(alias))
        if span:
            return _flag(path, label, value, "verified", 100, text.evidence(*span))
    return check_text(text, path, label, value)


def _month_of(value_norm: str) -> int | None:
    for i, name in enumerate(_MONTHS):
        if re.search(rf"\b{name}", value_norm):
            return i + 1
    numeric = re.search(r"\b(0?[1-9]|1[0-2])\s*[/.-]\s*(19|20)\d{2}\b", value_norm)
    return int(numeric.group(1)) if numeric else None


def check_date(text: ResumeText, path: str, label: str, value: str) -> VerificationFlag:
    value_norm = normalize(value)
    if value_norm in _PRESENT:
        for word in _PRESENT:
            span = text.find(word)
            if span:
                return _flag(path, label, value, "verified", 100, text.evidence(*span))
        return _flag(path, label, value, "unverified", 0)

    year = re.search(r"(19|20)\d{2}", value_norm)
    if not year:
        return check_text(text, path, label, value)
    month = _month_of(value_norm)
    year_found = False
    for match in re.finditer(rf"(?<!\d){year.group(0)}(?!\d)", text.norm):
        year_found = True
        if month is None:
            return _flag(path, label, value, "verified", 100, text.evidence(*match.span()))
        before = text.norm[max(0, match.start() - 15):match.start()]
        if _MONTHS[month - 1] in before or re.search(rf"(?<!\d)0?{month}\s*[/.-]\s*$", before):
            return _flag(path, label, value, "verified", 100, text.evidence(match.start() - len(before), match.end()))
    if year_found:
        return _flag(path, label, value, "partial", 60)  # the year is there, the month isn't
    return _flag(path, label, value, "unverified", 0)


def check_phone(text: ResumeText, path: str, value: str) -> VerificationFlag:
    digits = re.sub(r"\D", "", value)
    status = "verified" if digits and digits in text.digits else "unverified"
    return _flag(path, "Phone", value, status, 100 if status == "verified" else 0)


def verify_resume(parsed: ParsedResume, skills: list[str] | None = None) -> VerifiedResume:
    """`skills` is the merged skill list (skills section, projects and
    experience); it defaults to the parsed skills section."""
    text = ResumeText(parsed.raw_text)
    flags: list[VerificationFlag] = []

    def add(flag: VerificationFlag | None):
        if flag is not None:
            flags.append(flag)

    b = parsed.basics
    if b.name:
        add(check_text(text, "basics.name", "Name", b.name))
    if b.email:
        add(check_text(text, "basics.email", "Email", b.email))
    if b.phone:
        add(check_phone(text, "basics.phone", b.phone))
    if b.location:
        add(check_text(text, "basics.location", "Location", b.location))

    for i, skill in enumerate(skills if skills is not None else parsed.skills):
        add(check_skill(text, f"skills[{i}]", skill))

    for i, job in enumerate(parsed.experience):
        n = f"Experience {i + 1}"
        if job.company:
            add(check_text(text, f"experience[{i}].company", f"{n} · company", job.company))
        if job.title:
            add(check_text(text, f"experience[{i}].title", f"{n} · title", job.title))
        if job.start_date:
            add(check_date(text, f"experience[{i}].start_date", f"{n} · start date", job.start_date))
        if job.end_date:
            add(check_date(text, f"experience[{i}].end_date", f"{n} · end date", job.end_date))
        for j, bullet in enumerate(job.bullets):
            add(check_text(text, f"experience[{i}].bullets[{j}]", f"{n} · bullet {j + 1}", bullet))

    for i, edu in enumerate(parsed.education):
        n = f"Education {i + 1}"
        add(check_text(text, f"education[{i}].institution", f"{n} · institution", edu.institution))
        if edu.degree:
            add(check_text(text, f"education[{i}].degree", f"{n} · degree", edu.degree))
        if edu.field:
            add(check_text(text, f"education[{i}].field", f"{n} · field", edu.field))
        if edu.graduation_date:
            add(check_date(text, f"education[{i}].graduation_date", f"{n} · graduation date", edu.graduation_date))

    for i, project in enumerate(parsed.projects):
        n = f"Project {i + 1}"
        add(check_text(text, f"projects[{i}].name", f"{n} · name", project.name))
        for j, tech in enumerate(project.technologies):
            add(check_skill(text, f"projects[{i}].technologies[{j}]", tech, f"{n} · technology"))
        if project.link:
            add(check_text(text, f"projects[{i}].link", f"{n} · link", project.link))
        for j, bullet in enumerate(project.bullets):
            add(check_text(text, f"projects[{i}].bullets[{j}]", f"{n} · bullet {j + 1}", bullet))

    return VerifiedResume(
        parsed=parsed,
        flags=flags,
        flagged_count=sum(f.status == "unverified" for f in flags),
        partial_count=sum(f.status == "partial" for f in flags),
    )
